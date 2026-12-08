"""Coach Agent for progress monitoring, difficulty detection, and dynamic replanning."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from agents.explainer_agent import BilingualExplanation, ExplainerAgent
from agents.intake_agent import IntakeAgent
from agents.planner_agent import GeneratedRoadmap, PlannerAgent
from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

VALID_PROGRESS_STATUSES = ("not_started", "in_progress", "completed", "needs_review")
VALID_PACE_FEEDBACK = ("too_slow", "just_right", "too_fast")


@dataclass(frozen=True)
class DifficultyAssessment:
    """Result of CoachAgent evaluating whether a student needs roadmap replanning."""

    difficulty_detected: bool
    recommended_pacing_mode: str
    trigger_reason: str


@dataclass(frozen=True)
class ReplanningOutcome:
    """Result returned after dynamic roadmap replanning."""

    new_roadmap: GeneratedRoadmap
    preserved_course_ids: tuple[str, ...]
    explanation: BilingualExplanation
    trigger_reason: str


class CoachAgent:
    """Monitors module completion, evaluates student feedback, and triggers replanning."""

    def __init__(
        self,
        db: DatabaseManager,
        explainer: Optional[ExplainerAgent] = None,
    ) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)
        self.planner_agent = PlannerAgent(db)
        self.explainer_agent = explainer or ExplainerAgent()

    def update_module_status(
        self,
        student_id: int,
        course_id: str,
        status: str,
        hours_spent: float = 0.0,
        roadmap_id: Optional[int] = None,
    ) -> None:
        """Persist updated module completion state."""
        if status not in VALID_PROGRESS_STATUSES:
            raise ValueError(f"Invalid module status: '{status}'.")
        if hours_spent < 0:
            raise ValueError("hours_spent cannot be negative.")

        completion_pct = 100.0 if status == "completed" else (50.0 if status == "in_progress" else 25.0 if status == "needs_review" else 0.0)
        self.db.upsert_module_progress(
            student_id=student_id,
            course_id=course_id,
            roadmap_id=roadmap_id,
            status=status,
            completion_percent=completion_pct,
            hours_spent=hours_spent,
        )
        logger.info(
            "Updated progress student_id=%d course=%s status=%s hours=%.1f",
            student_id,
            course_id,
            status,
            hours_spent,
        )

    @staticmethod
    def evaluate_difficulty_signal(
        difficulty_rating: int,
        pace_feedback: str,
        needs_help: bool,
        module_status: str = "in_progress",
    ) -> DifficultyAssessment:
        """Detect learning struggles or pace mismatches from feedback and status."""
        if not (1 <= difficulty_rating <= 5):
            raise ValueError("difficulty_rating must be between 1 and 5.")
        if pace_feedback not in VALID_PACE_FEEDBACK:
            raise ValueError(f"Invalid pace_feedback: '{pace_feedback}'.")

        reasons = []
        if difficulty_rating >= 4:
            reasons.append(f"high difficulty rating ({difficulty_rating}/5)")
        if pace_feedback == "too_fast":
            reasons.append("pace reported as too fast")
        if needs_help:
            reasons.append("student requested coaching support")
        if module_status == "needs_review":
            reasons.append("module flagged for review")

        if reasons:
            return DifficultyAssessment(
                difficulty_detected=True,
                recommended_pacing_mode="reinforce",
                trigger_reason="; ".join(reasons),
            )

        if pace_feedback == "too_slow" and difficulty_rating <= 2:
            return DifficultyAssessment(
                difficulty_detected=True,
                recommended_pacing_mode="accelerate",
                trigger_reason="student mastering modules quickly (pace reported as too slow)",
            )

        return DifficultyAssessment(
            difficulty_detected=False,
            recommended_pacing_mode="standard",
            trigger_reason="Steady learning pace maintained.",
        )

    def submit_feedback_and_check_replan(
        self,
        student_id: int,
        domain_id: str,
        course_id: str,
        difficulty_rating: int,
        pace_feedback: str,
        needs_help: bool,
        comments: str = "",
        module_status: str = "in_progress",
        auto_replan: bool = True,
    ) -> tuple[DifficultyAssessment, Optional[ReplanningOutcome]]:
        """Save student feedback, detect difficulties, and optionally replan the roadmap."""
        active_roadmap = self.db.get_active_roadmap(student_id=student_id, domain_id=domain_id)
        roadmap_id = int(active_roadmap["id"]) if active_roadmap else None

        self.db.save_feedback(
            student_id=student_id,
            course_id=course_id,
            roadmap_id=roadmap_id,
            difficulty_rating=difficulty_rating,
            pace_feedback=pace_feedback,
            needs_help=needs_help,
            comments=comments,
        )

        assessment = self.evaluate_difficulty_signal(
            difficulty_rating=difficulty_rating,
            pace_feedback=pace_feedback,
            needs_help=needs_help,
            module_status=module_status,
        )

        outcome: Optional[ReplanningOutcome] = None
        if assessment.difficulty_detected and auto_replan:
            outcome = self.replan_roadmap(
                student_id=student_id,
                domain_id=domain_id,
                trigger_reason=assessment.trigger_reason,
                pacing_mode=assessment.recommended_pacing_mode,
            )

        return assessment, outcome

    def replan_roadmap(
        self,
        student_id: int,
        domain_id: str,
        trigger_reason: str,
        pacing_mode: str = "reinforce",
    ) -> ReplanningOutcome:
        """Replan the active roadmap while strictly preserving all completed modules."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        previous_roadmap = self.db.get_active_roadmap(student_id=student_id, domain_id=domain_id)
        previous_roadmap_id = int(previous_roadmap["id"]) if previous_roadmap else None

        completed_ids = self.db.get_completed_course_ids(student_id)
        domain_courses = {str(c["course_id"]) for c in self.db.list_courses(domain_id=domain_id)}
        preserved_ids = tuple(sorted(set(completed_ids) & domain_courses))

        new_roadmap = self.planner_agent.generate_roadmap(
            student_id=student_id,
            domain_id=domain_id,
            pacing_mode=pacing_mode,
            summary_note=f"Replanned pathway ({trigger_reason}). Preserved {len(preserved_ids)} completed module(s).",
        )

        domain = get_domain(domain_id)
        domain_name = domain.display_name if domain else domain_id

        explanation = self.explainer_agent.explain_roadmap_change(
            student_name=student.full_name,
            domain_name=domain_name,
            trigger_reason=trigger_reason,
            preserved_courses=preserved_ids,
            new_weekly_hours=new_roadmap.weekly_hours_budget,
            estimated_weeks=new_roadmap.estimated_weeks,
        )

        self.db.record_replanning_event(
            student_id=student_id,
            previous_roadmap_id=previous_roadmap_id,
            new_roadmap_id=new_roadmap.roadmap_id,
            trigger_reason=trigger_reason,
            preserved_course_ids=preserved_ids,
            explanation_en=explanation.explanation_en,
            explanation_ta=explanation.explanation_ta,
        )

        logger.info(
            "Replanned roadmap student_id=%d domain=%s new_id=%d preserved=%d",
            student_id,
            domain_id,
            new_roadmap.roadmap_id,
            len(preserved_ids),
        )

        return ReplanningOutcome(
            new_roadmap=new_roadmap,
            preserved_course_ids=preserved_ids,
            explanation=explanation,
            trigger_reason=trigger_reason,
        )


LearningCoachAgent = CoachAgent

