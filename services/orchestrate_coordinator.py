"""Python State-Machine Coordinator and IBM watsonx Orchestrate Integration Layer."""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, TypeVar

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

from core.config import load_config
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

T = TypeVar("T")


class WorkflowState(str, Enum):
    """Finite state machine states matching the LearnMate multi-agent pipeline."""

    INTAKE = "INTAKE"
    ASSESSMENT = "ASSESSMENT"
    SKILL_ANALYSIS = "SKILL_ANALYSIS"
    PLANNING = "PLANNING"
    COACHING = "COACHING"
    REPLANNING = "REPLANNING"


@dataclass(frozen=True)
class OrchestrationStatus:
    """Current workflow state and next recommended agent action."""

    student_id: Optional[int]
    domain_id: str
    current_state: WorkflowState
    next_agent: str
    completed_steps: tuple[str, ...]
    orchestrate_mode: str


@dataclass(frozen=True)
class AgentExecutionOutcome:
    """Audited result of running a coordinated agent step."""

    agent_name: str
    workflow_state: str
    execution_mode: str
    deduplicated: bool
    retry_count: int
    duration_ms: float
    payload: Any


class WatsonxOrchestrateError(Exception):
    """Raised when an IBM watsonx Orchestrate remote call fails."""


class WatsonxOrchestrateClient:
    """Adapter for IBM watsonx Orchestrate agent skills with bounded retries."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[int] = None,
        max_retries: int = 2,
    ) -> None:
        config = load_config()
        self.base_url = (
            base_url if base_url is not None else os.getenv("WATSONX_ORCHESTRATE_URL", "")
        ).strip().rstrip("/")
        self._api_key = (
            api_key if api_key is not None else os.getenv("WATSONX_ORCHESTRATE_API_KEY", "")
        ).strip()
        self.timeout_seconds = timeout_seconds or config.watsonx_timeout_seconds
        self.max_retries = max(0, int(max_retries))

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self._api_key)

    def dispatch_skill_run(
        self, skill_name: str, payload: Dict[str, Any]
    ) -> tuple[Dict[str, Any], int]:
        """Trigger a remote watsonx Orchestrate skill execution with bounded retries."""
        if not self.is_configured:
            raise WatsonxOrchestrateError(
                "WATSONX_ORCHESTRATE_URL / WATSONX_ORCHESTRATE_API_KEY not configured."
            )
        if requests is None:
            raise WatsonxOrchestrateError("The 'requests' library is required.")

        endpoint = f"{self.base_url}/v1/skills/{skill_name}/runs"
        last_error: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            try:
                response = requests.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"input": payload},
                    timeout=self.timeout_seconds,
                )
                if response.status_code in (200, 201, 202):
                    return dict(response.json()), attempt

                if response.status_code >= 500 and attempt < self.max_retries:
                    logger.warning(
                        "watsonx Orchestrate transient HTTP %d (attempt %d/%d).",
                        response.status_code,
                        attempt + 1,
                        self.max_retries + 1,
                    )
                    time.sleep(0.25 * (attempt + 1))
                    continue

                raise WatsonxOrchestrateError(
                    f"watsonx Orchestrate returned HTTP {response.status_code}."
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt < self.max_retries:
                    logger.warning(
                        "watsonx Orchestrate network retry (%d/%d): %s",
                        attempt + 1,
                        self.max_retries + 1,
                        exc,
                    )
                    time.sleep(0.25 * (attempt + 1))
                    continue
                raise WatsonxOrchestrateError(f"Orchestrate network error: {exc}") from exc

        raise WatsonxOrchestrateError(f"Orchestrate execution failed: {last_error}")


class OrchestrationStateMachine:
    """Deterministic Python state machine + audited IBM watsonx Orchestrate coordinator."""

    def __init__(
        self,
        db: DatabaseManager,
        orchestrate_client: Optional[WatsonxOrchestrateClient] = None,
    ) -> None:
        self.db = db
        self.orchestrate = orchestrate_client or WatsonxOrchestrateClient()

    @staticmethod
    def build_fingerprint(agent_name: str, payload: Dict[str, Any]) -> str:
        serialized = json.dumps({"agent": agent_name, "payload": payload}, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]

    def execute_agent_step(
        self,
        student_id: Optional[int],
        agent_name: str,
        workflow_state: WorkflowState,
        skill_name: str,
        payload: Dict[str, Any],
        local_handler: Callable[[], T],
        dedupe_window_seconds: int = 5,
    ) -> AgentExecutionOutcome:
        """Execute an agent step with deduplication, retry tracking, and SQLite audit logs."""
        fingerprint = self.build_fingerprint(agent_name, payload)

        if dedupe_window_seconds > 0:
            recent = self.db.find_recent_successful_execution(
                student_id=student_id,
                agent_name=agent_name,
                request_fingerprint=fingerprint,
                within_seconds=dedupe_window_seconds,
            )
            if recent is not None:
                self.db.log_agent_execution(
                    student_id=student_id,
                    agent_name=agent_name,
                    workflow_state=workflow_state.value,
                    execution_mode=str(recent["execution_mode"]),
                    request_fingerprint=fingerprint,
                    status="deduplicated",
                    retry_count=0,
                    duration_ms=0.0,
                )
                return AgentExecutionOutcome(
                    agent_name=agent_name,
                    workflow_state=workflow_state.value,
                    execution_mode=str(recent["execution_mode"]),
                    deduplicated=True,
                    retry_count=0,
                    duration_ms=0.0,
                    payload=None,
                )

        started_at = time.perf_counter()
        retry_count = 0
        execution_mode = "local_state_machine"
        remote_error = ""

        if self.orchestrate.is_configured:
            try:
                _, retry_count = self.orchestrate.dispatch_skill_run(
                    skill_name=skill_name,
                    payload=payload,
                )
                execution_mode = "watsonx_orchestrate"
            except WatsonxOrchestrateError as exc:
                remote_error = str(exc)
                logger.warning(
                    "watsonx Orchestrate unavailable for %s; falling back to local state machine: %s",
                    agent_name,
                    exc,
                )

        try:
            result = local_handler()
            elapsed_ms = (time.perf_counter() - started_at) * 1000.0
            self.db.log_agent_execution(
                student_id=student_id,
                agent_name=agent_name,
                workflow_state=workflow_state.value,
                execution_mode=execution_mode,
                request_fingerprint=fingerprint,
                status="succeeded",
                retry_count=retry_count,
                duration_ms=elapsed_ms,
                error_message=remote_error,
            )
            return AgentExecutionOutcome(
                agent_name=agent_name,
                workflow_state=workflow_state.value,
                execution_mode=execution_mode,
                deduplicated=False,
                retry_count=retry_count,
                duration_ms=elapsed_ms,
                payload=result,
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - started_at) * 1000.0
            self.db.log_agent_execution(
                student_id=student_id,
                agent_name=agent_name,
                workflow_state=workflow_state.value,
                execution_mode=execution_mode,
                request_fingerprint=fingerprint,
                status="failed",
                retry_count=retry_count,
                duration_ms=elapsed_ms,
                error_message=f"{remote_error} | {exc}".strip(" |"),
            )
            raise

    def evaluate_state(
        self, student_id: Optional[int], domain_id: str
    ) -> OrchestrationStatus:
        """Determine the student's current pipeline state from persisted SQLite records."""
        mode = (
            "IBM watsonx Orchestrate Connected"
            if self.orchestrate.is_configured
            else "Local Python State Machine (watsonx Orchestrate not configured)"
        )

        if student_id is None or self.db.get_student_by_id(student_id) is None:
            return OrchestrationStatus(
                student_id=None,
                domain_id=domain_id,
                current_state=WorkflowState.INTAKE,
                next_agent="IntakeAgent",
                completed_steps=(),
                orchestrate_mode=mode,
            )

        completed: List[str] = ["IntakeAgent"]
        latest_assessment = self.db.get_latest_assessment(
            student_id=student_id, domain_id=domain_id, completed_only=True
        )
        if latest_assessment is None:
            return OrchestrationStatus(
                student_id=student_id,
                domain_id=domain_id,
                current_state=WorkflowState.ASSESSMENT,
                next_agent="AssessmentAgent",
                completed_steps=tuple(completed),
                orchestrate_mode=mode,
            )

        completed.append("AssessmentAgent")
        skills = self.db.get_student_skills(student_id=student_id, domain_id=domain_id)
        if not skills:
            return OrchestrationStatus(
                student_id=student_id,
                domain_id=domain_id,
                current_state=WorkflowState.SKILL_ANALYSIS,
                next_agent="SkillGapAgent & CareerReadinessAgent",
                completed_steps=tuple(completed),
                orchestrate_mode=mode,
            )

        completed.extend(["SkillGapAgent", "CareerReadinessAgent"])
        roadmap = self.db.get_active_roadmap(student_id=student_id, domain_id=domain_id)
        if roadmap is None:
            return OrchestrationStatus(
                student_id=student_id,
                domain_id=domain_id,
                current_state=WorkflowState.PLANNING,
                next_agent="PlannerAgent",
                completed_steps=tuple(completed),
                orchestrate_mode=mode,
            )

        completed.extend(["PlannerAgent", "ExplainerAgent"])
        feedback_rows = self.db.list_student_feedback(student_id)
        needs_replan = any(
            int(f["difficulty_rating"]) >= 4
            or int(f["needs_help"]) == 1
            or f["pace_feedback"] == "too_fast"
            for f in feedback_rows[:1]
        )

        if needs_replan:
            return OrchestrationStatus(
                student_id=student_id,
                domain_id=domain_id,
                current_state=WorkflowState.REPLANNING,
                next_agent="RoadmapRecoveryAgent -> PlannerAgent -> ExplainerAgent",
                completed_steps=tuple(completed),
                orchestrate_mode=mode,
            )

        return OrchestrationStatus(
            student_id=student_id,
            domain_id=domain_id,
            current_state=WorkflowState.COACHING,
            next_agent="LearningCoachAgent & ProjectAgent",
            completed_steps=tuple(completed),
            orchestrate_mode=mode,
        )

    @staticmethod
    def build_orchestrate_skill_spec() -> Dict[str, Any]:
        """Generate an OpenAPI 3.0 skill contract for IBM watsonx Orchestrate import."""
        return {
            "openapi": "3.0.3",
            "info": {
                "title": "LearnMate Agentic Course Pathway Coach Skills",
                "version": "2.0.0",
                "description": (
                    "Multi-agent skills for intake, adaptive assessment, skill gap radar, "
                    "career readiness, prerequisite planning, recovery replanning, spaced revision, "
                    "project recommendations, and IBM Granite explanations."
                ),
            },
            "paths": {
                "/agents/intake": {
                    "post": {
                        "operationId": "registerStudentProfile",
                        "summary": "Collect learner profile, interests, career goal, and preferences.",
                    }
                },
                "/agents/assessment": {
                    "post": {
                        "operationId": "runAdaptiveAssessment",
                        "summary": "Conduct adaptive questions and update topic skill estimates.",
                    }
                },
                "/agents/skill-gap": {
                    "post": {
                        "operationId": "analyzeSkillGaps",
                        "summary": "Compare learner skills against target career requirements.",
                    }
                },
                "/agents/career-readiness": {
                    "post": {
                        "operationId": "evaluateCareerReadiness",
                        "summary": "Evaluate role readiness with supporting evidence.",
                    }
                },
                "/agents/planner": {
                    "post": {
                        "operationId": "generateLearningRoadmap",
                        "summary": "Generate a prerequisite-validated weekly course roadmap.",
                    }
                },
                "/agents/recovery": {
                    "post": {
                        "operationId": "recoverLearningPathway",
                        "summary": "Detect missed deadlines/struggles and propose recovery plans.",
                    }
                },
                "/agents/revision": {
                    "post": {
                        "operationId": "scheduleKnowledgeRevision",
                        "summary": "Schedule and evaluate spaced revision activities.",
                    }
                },
                "/agents/projects": {
                    "post": {
                        "operationId": "recommendLearningProjects",
                        "summary": "Recommend progressive skill-mapped mini-projects.",
                    }
                },
                "/agents/explainer": {
                    "post": {
                        "operationId": "explainWithGranite",
                        "summary": "Generate English and Tamil explanations using IBM Granite.",
                    }
                },
            },
        }
