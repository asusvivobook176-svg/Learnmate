"""Learning Motivation System: positive milestones, non-punitive streaks, and weekly encouragement."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional

from agents.intake_agent import IntakeAgent
from database.db_manager import DatabaseManager


@dataclass(frozen=True)
class MotivationOverview:
    """Learner motivation summary, earned badges, and supportive weekly prompt."""

    student_id: int
    study_streak_days: int
    last_study_date: Optional[str]
    earned_badges: tuple[Dict[str, object], ...]
    newly_awarded_titles: tuple[str, ...]
    weekly_summary_message: str
    positive_notification: str


class MotivationService:
    """Manages non-punitive study streaks, milestones, and encouraging summaries."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)

    def record_study_activity(
        self, student_id: int, activity_date: Optional[date] = None
    ) -> tuple[int, str]:
        """Update non-punitive study streak and return (streak_days, supportive_message)."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        today = activity_date or date.today()
        today_str = today.isoformat()
        last_str = (student.last_study_date or "").strip()
        current_streak = int(student.study_streak_days or 0)

        if last_str == today_str:
            new_streak = max(1, current_streak)
            msg = f"Logged learning activity today ({new_streak}-day active streak)."
        elif last_str == (today - timedelta(days=1)).isoformat():
            new_streak = current_streak + 1
            msg = f"Momentum growing! {new_streak} consecutive day(s) of learning recorded."
        else:
            new_streak = 1
            if current_streak > 0:
                msg = (
                    "Welcome back to your learning flow! Every session restarts your "
                    "progress smoothly—day 1 of your fresh streak is underway."
                )
            else:
                msg = "Great start—day 1 of your learning streak is logged!"

        self.db.update_student_streak(
            student_id=student_id, streak_days=new_streak, last_study_date=today_str
        )
        return new_streak, msg

    def evaluate_and_award_milestones(self, student_id: int) -> List[str]:
        """Check completed actions and idempotently award achievement badges."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            return []

        newly_awarded: List[str] = []

        def grant(key: str, title: str, desc: str) -> None:
            if self.db.award_milestone(
                student_id=student_id,
                milestone_key=key,
                badge_title=title,
                description=desc,
            ):
                newly_awarded.append(title)

        grant(
            "profile_started",
            "Pathfinder Profile",
            "Initialized personalized learning goals and study schedule.",
        )

        assessments = self.db.list_student_assessments(student_id)
        if assessments:
            grant(
                "first_assessment",
                "Skill Baseline Explorer",
                "Completed an adaptive skill diagnostic to pinpoint strengths and gaps.",
            )

        roadmaps = self.db.fetch_all(
            "SELECT id FROM roadmaps WHERE student_id = ? LIMIT 1;", (int(student_id),)
        )
        if roadmaps:
            grant(
                "first_roadmap",
                "Pathway Architect",
                "Generated a prerequisite-validated weekly course roadmap.",
            )

        completed_courses = self.db.get_completed_course_ids(student_id)
        if len(completed_courses) >= 1:
            grant(
                "first_module_done",
                "First Module Complete",
                "Finished your first structured learning module.",
            )
        if len(completed_courses) >= 3:
            grant(
                "three_modules_done",
                "Consistent Builder",
                "Completed 3+ course modules toward career readiness.",
            )

        completed_projects = [
            p for p in self.db.list_project_progress(student_id)
            if str(p["status"]) == "completed"
        ]
        if completed_projects:
            grant(
                "first_project_done",
                "Hands-On Maker",
                "Completed a skill-mapped practical mini-project.",
            )

        revisions = self.db.list_revision_schedule(student_id=student_id, status="completed")
        if any(float(r.get("post_revision_score") or 0.0) >= 70.0 for r in revisions):
            grant(
                "retention_champion",
                "Memory Anchor",
                "Reinforced learned topics with >=70% on a spaced revision check.",
            )

        if int(student.study_streak_days or 0) >= 3:
            grant(
                "steady_streak_3",
                "Steady Rhythm (3+ Days)",
                "Maintained a multi-day learning streak at a comfortable pace.",
            )

        return newly_awarded

    def get_motivation_overview(self, student_id: int) -> MotivationOverview:
        """Compute full motivation summary, earned badges, and positive notifications."""
        newly_awarded = self.evaluate_and_award_milestones(student_id)
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        badges = self.db.list_milestones(student_id)
        progress = self.db.get_student_progress(student_id)
        completed_count = sum(1 for p in progress if str(p["status"]) == "completed")
        hours_logged = round(sum(float(p.get("hours_spent") or 0.0) for p in progress), 1)
        projects_done = sum(
            1 for p in self.db.list_project_progress(student_id) if str(p["status"]) == "completed"
        )

        weekly_msg = (
            f"Summary for {student.full_name}: {completed_count} module(s) completed, "
            f"{projects_done} project(s) shipped, {hours_logged:.1f} total study hour(s) logged, "
            f"and {len(badges)} milestone badge(s) earned."
        )

        if newly_awarded:
            notif = f"New milestone unlocked: {', '.join(newly_awarded)}!"
        elif completed_count == 0:
            notif = "Tip: Start with just one short module or starter project to build easy momentum."
        else:
            notif = (
                f"You have completed {completed_count} module(s) at your own sustainable pace—keep going!"
            )

        return MotivationOverview(
            student_id=student_id,
            study_streak_days=int(student.study_streak_days or 0),
            last_study_date=student.last_study_date,
            earned_badges=tuple(badges),
            newly_awarded_titles=tuple(newly_awarded),
            weekly_summary_message=weekly_msg,
            positive_notification=notif,
        )
