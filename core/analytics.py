"""Student progress, assessment trends, retention deltas, and career readiness analytics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

from agents.intake_agent import IntakeAgent, StudentProfile
from core.domains import get_domain
from core.skill_analyzer import SkillAnalyzer, SkillGapReport
from database.db_manager import DatabaseManager


@dataclass(frozen=True)
class StudentAnalyticsSummary:
    """Aggregated real-time learning metrics computed from SQLite."""

    student: StudentProfile
    completed_modules: int
    in_progress_modules: int
    needs_review_modules: int
    total_tracked_modules: int
    completion_rate_percent: float
    total_hours_logged: float
    feedback_count: int
    average_difficulty_rating: float
    replanning_count: int
    domain_reports: tuple[SkillGapReport, ...]


@dataclass(frozen=True)
class DetailedAnalyticsReport:
    """Expanded analytics payload backing the interactive Learning Analytics dashboard."""

    summary: StudentAnalyticsSummary
    pending_modules: int
    planned_roadmap_hours: float
    completed_projects: int
    in_progress_projects: int
    completed_revisions: int
    pending_revisions: int
    average_retention_delta: float
    assessment_trend: tuple[Dict[str, object], ...]
    module_breakdown: Dict[str, int]
    replanning_events: tuple[Dict[str, object], ...]
    recent_agent_logs: tuple[Dict[str, object], ...]


class AnalyticsService:
    """Computes student progress, readiness, retention, and coaching analytics from SQLite."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)
        self.skill_analyzer = SkillAnalyzer(db)

    def get_student_analytics(self, student_id: int) -> StudentAnalyticsSummary:
        """Aggregate verified progress, readiness, feedback, and replanning metrics."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        progress_rows = self.db.get_student_progress(student_id)
        completed = sum(1 for r in progress_rows if r["status"] == "completed")
        in_progress = sum(1 for r in progress_rows if r["status"] == "in_progress")
        needs_review = sum(1 for r in progress_rows if r["status"] == "needs_review")
        total_tracked = len(progress_rows)
        completion_rate = round((completed / total_tracked) * 100.0, 1) if total_tracked else 0.0
        total_hours = round(sum(float(r.get("hours_spent") or 0.0) for r in progress_rows), 1)

        feedback_rows = self.db.list_student_feedback(student_id)
        feedback_count = len(feedback_rows)
        avg_difficulty = (
            round(
                sum(float(f["difficulty_rating"]) for f in feedback_rows) / feedback_count,
                2,
            )
            if feedback_count
            else 0.0
        )

        replan_rows = self.db.list_replanning_history(student_id)

        target_domains = list(student.interests) or ["frontend_development", "ui_ux_design"]
        domain_reports = tuple(
            self.skill_analyzer.analyze_domain(student_id=student_id, domain_id=d_id)
            for d_id in target_domains
            if get_domain(d_id) is not None
        )

        return StudentAnalyticsSummary(
            student=student,
            completed_modules=completed,
            in_progress_modules=in_progress,
            needs_review_modules=needs_review,
            total_tracked_modules=total_tracked,
            completion_rate_percent=completion_rate,
            total_hours_logged=total_hours,
            feedback_count=feedback_count,
            average_difficulty_rating=avg_difficulty,
            replanning_count=len(replan_rows),
            domain_reports=domain_reports,
        )

    def get_detailed_analytics(self, student_id: int) -> DetailedAnalyticsReport:
        """Compute full interactive analytics across modules, assessments, revisions, and projects."""
        summary = self.get_student_analytics(student_id)
        progress_rows = self.db.get_student_progress(student_id)
        not_started = sum(1 for r in progress_rows if r["status"] == "not_started")
        pending_modules = summary.in_progress_modules + summary.needs_review_modules + not_started

        planned_hours = 0.0
        for d_id in summary.student.interests:
            rm = self.db.get_active_roadmap(student_id=student_id, domain_id=d_id)
            if rm:
                planned_hours += float(rm.get("total_hours") or 0.0)

        projects = self.db.list_project_progress(student_id)
        completed_projects = sum(1 for p in projects if str(p["status"]) == "completed")
        in_progress_projects = sum(1 for p in projects if str(p["status"]) == "in_progress")

        completed_revs = self.db.list_revision_schedule(student_id=student_id, status="completed")
        pending_revs = self.db.list_revision_schedule(student_id=student_id, status="pending")
        deltas = [
            float(r["post_revision_score"]) - float(r["pre_revision_score"])
            for r in completed_revs
            if r.get("post_revision_score") is not None
        ]
        avg_delta = round(sum(deltas) / len(deltas), 1) if deltas else 0.0

        assessments = self.db.list_student_assessments(student_id)
        trend = tuple(
            {
                "attempt": idx + 1,
                "domain_id": str(a["domain_id"]),
                "overall_score": float(a.get("overall_score") or 0.0),
                "completed_at": str(a.get("completed_at") or ""),
            }
            for idx, a in enumerate(assessments)
        )

        replan_events = tuple(self.db.list_replanning_history(student_id))
        agent_logs = tuple(self.db.list_agent_executions(student_id=student_id, limit=25))

        return DetailedAnalyticsReport(
            summary=summary,
            pending_modules=pending_modules,
            planned_roadmap_hours=round(planned_hours, 1),
            completed_projects=completed_projects,
            in_progress_projects=in_progress_projects,
            completed_revisions=len(completed_revs),
            pending_revisions=len(pending_revs),
            average_retention_delta=avg_delta,
            assessment_trend=trend,
            module_breakdown={
                "Completed": summary.completed_modules,
                "In Progress": summary.in_progress_modules,
                "Needs Review": summary.needs_review_modules,
                "Not Started": not_started,
            },
            replanning_events=replan_events,
            recent_agent_logs=agent_logs,
        )

    def get_cohort_overview(self) -> Dict[str, object]:
        """Compute non-synthetic cohort summary across all stored SQLite students."""
        students = self.intake_agent.list_students()
        courses = self.db.list_courses()
        assessments = self.db.fetch_all("SELECT * FROM assessments WHERE status = 'completed';")
        roadmaps = self.db.fetch_all("SELECT * FROM roadmaps WHERE status = 'active';")

        avg_assessment_score = (
            round(
                sum(float(a.get("overall_score") or 0.0) for a in assessments) / len(assessments),
                1,
            )
            if assessments
            else 0.0
        )

        return {
            "total_students": len(students),
            "total_courses": len(courses),
            "completed_assessments": len(assessments),
            "active_roadmaps": len(roadmaps),
            "average_assessment_score": avg_assessment_score,
        }
