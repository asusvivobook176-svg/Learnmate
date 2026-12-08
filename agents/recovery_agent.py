"""Intelligent Roadmap Recovery Agent for detecting missed deadlines and proposing non-blaming recovery plans."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import List, Optional

from agents.explainer_agent import BilingualExplanation, ExplainerAgent
from agents.intake_agent import IntakeAgent
from agents.planner_agent import GeneratedRoadmap, PlannerAgent
from core.auth import assert_student_access
from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)


@dataclass(frozen=True)
class RecoveryCheckResult:
    """Diagnosis of overdue or stalled roadmap modules without blaming the learner."""

    needs_recovery: bool
    overdue_courses: tuple[str, ...]
    stalled_courses: tuple[str, ...]
    preserved_completed_courses: tuple[str, ...]
    recommended_weekly_hours: float
    supportive_message: str


@dataclass(frozen=True)
class RecoveryProposal:
    """Proposed recovery roadmap awaiting explicit human approval."""

    proposed_roadmap: GeneratedRoadmap
    check_result: RecoveryCheckResult
    explanation: BilingualExplanation


class RoadmapRecoveryAgent:
    """Detects missed deadlines or learning stalls and creates realistic recovery proposals."""

    def __init__(
        self,
        db: DatabaseManager,
        explainer: Optional[ExplainerAgent] = None,
    ) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)
        self.planner_agent = PlannerAgent(db)
        self.explainer_agent = explainer or ExplainerAgent()

    def detect_recovery_needs(
        self,
        student_id: int,
        domain_id: str,
        reference_date: Optional[date] = None,
    ) -> RecoveryCheckResult:
        """Inspect active roadmap deadlines, incomplete modules, and struggles."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        today_str = (reference_date or date.today()).isoformat()
        active_roadmap = self.db.get_active_roadmap(student_id=student_id, domain_id=domain_id)
        if active_roadmap is None:
            return RecoveryCheckResult(
                needs_recovery=False,
                overdue_courses=(),
                stalled_courses=(),
                preserved_completed_courses=(),
                recommended_weekly_hours=student.weekly_study_hours,
                supportive_message="Generate an active roadmap first to track module milestones.",
            )

        items = self.db.list_roadmap_items(int(active_roadmap["id"]))
        progress_map = {
            str(p["course_id"]): p for p in self.db.get_student_progress(student_id)
        }

        overdue: List[str] = []
        stalled: List[str] = []
        preserved: List[str] = []

        for item in items:
            cid = str(item["course_id"])
            prog = progress_map.get(cid, {})
            status = str(prog.get("status") or ("completed" if item["is_locked_completed"] else "not_started"))
            if status == "completed":
                preserved.append(cid)
                continue

            due_date = str(item.get("due_date") or "").strip()
            if due_date and due_date < today_str:
                overdue.append(cid)
            elif status == "needs_review":
                stalled.append(cid)

        needs_recovery = bool(overdue or stalled)
        if needs_recovery:
            # Gently adjust pace down by 20% (min 3 hrs/wk) so the learner can catch up sustainably
            rec_hours = max(3.0, round(student.weekly_study_hours * 0.8, 1))
            supportive_message = (
                f"Schedules shift for every learner. {len(overdue)} module(s) passed their target date "
                f"and {len(stalled)} module(s) need reinforcement. Every single completed module "
                f"({len(preserved)}) stays safely preserved—we can rebalance the remaining modules around "
                f"a comfortable {rec_hours:.1f} hrs/week pace whenever you are ready."
            )
        else:
            rec_hours = student.weekly_study_hours
            supportive_message = (
                "You are right on pace with your current milestones—no recovery adjustments needed."
            )

        return RecoveryCheckResult(
            needs_recovery=needs_recovery,
            overdue_courses=tuple(overdue),
            stalled_courses=tuple(stalled),
            preserved_completed_courses=tuple(preserved),
            recommended_weekly_hours=rec_hours,
            supportive_message=supportive_message,
        )

    def propose_recovery_plan(
        self,
        student_id: int,
        domain_id: str,
        available_weekly_hours: Optional[float] = None,
        reference_date: Optional[date] = None,
    ) -> RecoveryProposal:
        """Create a non-destructive recovery proposal awaiting learner acceptance."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        check = self.detect_recovery_needs(
            student_id=student_id, domain_id=domain_id, reference_date=reference_date
        )
        chosen_hours = float(available_weekly_hours or check.recommended_weekly_hours)
        anchor = reference_date or date.today()

        proposal_notes = (
            f"Supportive recovery schedule rebalancing {len(check.overdue_courses)} overdue "
            f"and {len(check.stalled_courses)} review module(s) at {chosen_hours:.1f} hrs/week, "
            f"preserving {len(check.preserved_completed_courses)} completed module(s)."
        )

        proposed_roadmap = self.planner_agent.generate_roadmap(
            student_id=student_id,
            domain_id=domain_id,
            pacing_mode="reinforce",
            override_weekly_hours=chosen_hours,
            summary_note=proposal_notes,
            start_date=anchor,
            acceptance_status="proposed",
            proposal_notes=proposal_notes,
            supersede_existing=False,
            roadmap_status="active",
        )

        domain = get_domain(domain_id)
        domain_name = domain.display_name if domain else domain_id
        explanation = self.explainer_agent.explain_roadmap_change(
            student_name=student.full_name,
            domain_name=domain_name,
            trigger_reason=(
                "Supportive schedule recovery after missed target dates or modules needing review"
            ),
            preserved_courses=check.preserved_completed_courses,
            new_weekly_hours=proposed_roadmap.weekly_hours_budget,
            estimated_weeks=proposed_roadmap.estimated_weeks,
        )

        logger.info(
            "Proposed recovery roadmap id=%d for student_id=%d domain=%s",
            proposed_roadmap.roadmap_id,
            student_id,
            domain_id,
        )
        return RecoveryProposal(
            proposed_roadmap=proposed_roadmap,
            check_result=check,
            explanation=explanation,
        )

    def accept_recovery_plan(self, student_id: int, proposed_roadmap_id: int) -> None:
        """Promote a proposed recovery plan to the learner's active accepted roadmap."""
        roadmap = self.db.get_roadmap(proposed_roadmap_id)
        if roadmap is None:
            raise ValueError(f"Proposed roadmap id={proposed_roadmap_id} not found.")
        assert_student_access(student_id, int(roadmap["student_id"]))

        domain_id = str(roadmap["domain_id"])
        previous = self.db.get_active_roadmap(student_id=student_id, domain_id=domain_id)
        prev_id = int(previous["id"]) if previous and int(previous["id"]) != int(proposed_roadmap_id) else None

        # Supersede old accepted roadmaps, then accept this proposed roadmap
        if prev_id is not None:
            self.db.execute(
                "UPDATE roadmaps SET status = 'superseded' WHERE id = ?;",
                (prev_id,),
            )

        self.db.update_roadmap_acceptance(
            roadmap_id=proposed_roadmap_id,
            acceptance_status="accepted",
            status="active",
        )

        # Ensure module_progress entries exist for any newly included items
        existing_progress = {
            str(r["course_id"]) for r in self.db.get_student_progress(student_id)
        }
        for item in self.db.list_roadmap_items(proposed_roadmap_id):
            cid = str(item["course_id"])
            if cid not in existing_progress:
                self.db.upsert_module_progress(
                    student_id=student_id,
                    course_id=cid,
                    roadmap_id=proposed_roadmap_id,
                    status="not_started",
                    completion_percent=0.0,
                    hours_spent=0.0,
                )

        preserved = tuple(self.db.get_completed_course_ids(student_id))
        student = self.intake_agent.get_student(student_id)
        domain = get_domain(domain_id)
        explanation = self.explainer_agent.explain_roadmap_change(
            student_name=student.full_name if student else "Learner",
            domain_name=domain.display_name if domain else domain_id,
            trigger_reason="Learner accepted supportive roadmap recovery plan",
            preserved_courses=preserved,
            new_weekly_hours=student.weekly_study_hours if student else 6.0,
            estimated_weeks=int(roadmap["estimated_weeks"]),
        )
        self.db.record_replanning_event(
            student_id=student_id,
            previous_roadmap_id=prev_id,
            new_roadmap_id=proposed_roadmap_id,
            trigger_reason="Accepted supportive recovery plan",
            preserved_course_ids=preserved,
            explanation_en=explanation.explanation_en,
            explanation_ta=explanation.explanation_ta,
        )
        logger.info("Accepted recovery roadmap id=%d for student_id=%d", proposed_roadmap_id, student_id)

    def reject_recovery_plan(
        self, student_id: int, proposed_roadmap_id: int, reason: str = ""
    ) -> None:
        """Decline a proposed recovery plan while keeping the active roadmap untouched."""
        roadmap = self.db.get_roadmap(proposed_roadmap_id)
        if roadmap is None:
            raise ValueError(f"Proposed roadmap id={proposed_roadmap_id} not found.")
        assert_student_access(student_id, int(roadmap["student_id"]))

        note = reason.strip() or "Learner chose to keep current active pathway."
        self.db.update_roadmap_acceptance(
            roadmap_id=proposed_roadmap_id,
            acceptance_status="rejected",
            status="superseded",
            proposal_notes=note,
        )
        logger.info("Rejected recovery roadmap id=%d for student_id=%d", proposed_roadmap_id, student_id)
