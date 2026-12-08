"""What-If Roadmap Simulator comparing weekly commitments without mutating active DB plans."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence

from agents.intake_agent import IntakeAgent
from agents.planner_agent import PlannerAgent
from core.prerequisite_engine import CatalogCourse, PrerequisiteEngine
from core.skill_analyzer import SkillAnalyzer
from database.db_manager import DatabaseManager


@dataclass(frozen=True)
class SimulatedCourseStep:
    """Single course placement in a simulated What-If timeline."""

    course_id: str
    title: str
    topic: str
    difficulty: str
    duration_hours: float
    scheduled_week: int


@dataclass(frozen=True)
class SimulatedProjectMilestone:
    """Simulated week when a mini-project unlocks based on course order."""

    project_id: str
    title: str
    complexity_level: str
    unlock_week: int
    prerequisite_courses: tuple[str, ...]


@dataclass(frozen=True)
class WhatIfScenarioResult:
    """Projected schedule, workload, revision allowance, and milestones for one weekly hour option."""

    weekly_hours: float
    revision_hours_per_week: float
    effective_course_hours_per_week: float
    total_remaining_hours: float
    estimated_weeks: int
    projected_completion_date: str
    weekly_utilization_percent: float
    workload_label: str
    course_steps: tuple[SimulatedCourseStep, ...]
    project_milestones: tuple[SimulatedProjectMilestone, ...]


@dataclass(frozen=True)
class WhatIfComparisonReport:
    """Side-by-side comparison of candidate weekly study commitments."""

    student_id: int
    domain_id: str
    current_weekly_hours: float
    scenarios: tuple[WhatIfScenarioResult, ...]


def _classify_workload(weekly_hours: float) -> str:
    if weekly_hours < 6.0:
        return "Light & Flexible"
    if weekly_hours <= 12.0:
        return "Balanced Pace"
    return "Intensive Sprint"


class RoadmapSimulator:
    """Runs pure What-If pathway comparisons across weekly hour commitments."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)
        self.skill_analyzer = SkillAnalyzer(db)
        self.planner_agent = PlannerAgent(db)

    def simulate_scenarios(
        self,
        student_id: int,
        domain_id: str,
        weekly_hours_options: Sequence[float],
        include_revision_time: bool = True,
        start_date: Optional[date] = None,
    ) -> WhatIfComparisonReport:
        """Simulate multiple weekly study commitments without altering SQLite state."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise ValueError(f"Student id={student_id} not found.")

        course_rows = self.db.list_courses(domain_id=domain_id)
        if not course_rows:
            raise ValueError(f"No catalog courses found for domain '{domain_id}'.")

        catalog = [CatalogCourse.from_db_row(r) for r in course_rows]
        PrerequisiteEngine.validate_catalog(catalog)

        skill_report = self.skill_analyzer.analyze_domain(student_id=student_id, domain_id=domain_id)
        gap_topics, topic_scores = self.planner_agent._effective_topic_gaps_and_scores(
            student_id=student_id, domain_id=domain_id, skill_report=skill_report
        )

        completed_ids = set(self.db.get_completed_course_ids(student_id))
        target_ids: List[str] = []
        priority_scores: Dict[str, float] = {}

        for c in catalog:
            priority_scores[c.course_id] = self.planner_agent._score_course_relevance(
                course=c,
                student=student,
                gap_topics=gap_topics,
                topic_scores=topic_scores,
                pacing_mode="standard",
            )
            if c.course_id in completed_ids or c.topic in gap_topics or (c.difficulty == "advanced" and not gap_topics):
                target_ids.append(c.course_id)
        if not target_ids:
            target_ids = [c.course_id for c in catalog]

        ordered = PrerequisiteEngine.resolve_with_prerequisites(
            target_course_ids=target_ids,
            catalog=catalog,
            priority_scores=priority_scores,
        )
        remaining_courses = [c for c in ordered if c.course_id not in completed_ids]
        total_remaining_hours = round(sum(c.duration_hours for c in remaining_courses), 1)
        domain_projects = self.db.list_learning_projects(domain_id=domain_id)
        anchor = start_date or date.today()

        scenarios: List[WhatIfScenarioResult] = []
        cleaned_options = sorted({round(max(1.0, float(h)), 1) for h in weekly_hours_options})

        for weekly_hrs in cleaned_options:
            revision_hrs = round(min(2.0, weekly_hrs * 0.15), 1) if include_revision_time else 0.0
            effective_course_hrs = max(1.0, round(weekly_hrs - revision_hrs, 1))

            steps: List[SimulatedCourseStep] = []
            course_week_map: Dict[str, int] = {cid: 0 for cid in completed_ids}

            current_week = 1
            hours_in_week = 0.0
            for course in remaining_courses:
                if hours_in_week > 0 and (hours_in_week + course.duration_hours) > effective_course_hrs:
                    current_week += 1
                    hours_in_week = 0.0
                steps.append(
                    SimulatedCourseStep(
                        course_id=course.course_id,
                        title=course.title,
                        topic=course.topic,
                        difficulty=course.difficulty,
                        duration_hours=course.duration_hours,
                        scheduled_week=current_week,
                    )
                )
                course_week_map[course.course_id] = current_week
                hours_in_week += course.duration_hours

            est_weeks = (
                max(1, current_week)
                if remaining_courses
                else 1
            )
            projected_end = (anchor + timedelta(weeks=est_weeks)).isoformat()
            utilization = (
                round(
                    min(100.0, ((total_remaining_hours + (revision_hrs * est_weeks)) / (weekly_hrs * est_weeks)) * 100.0),
                    1,
                )
                if est_weeks > 0 and weekly_hrs > 0
                else 0.0
            )

            milestones: List[SimulatedProjectMilestone] = []
            for proj in domain_projects:
                prereqs = tuple(
                    str(x) for x in json.loads(str(proj["prerequisite_courses_json"] or "[]"))
                )
                unlock_wk = max(
                    (course_week_map.get(pr, est_weeks) for pr in prereqs),
                    default=1,
                )
                milestones.append(
                    SimulatedProjectMilestone(
                        project_id=str(proj["project_id"]),
                        title=str(proj["title"]),
                        complexity_level=str(proj["complexity_level"]),
                        unlock_week=unlock_wk,
                        prerequisite_courses=prereqs,
                    )
                )

            scenarios.append(
                WhatIfScenarioResult(
                    weekly_hours=weekly_hrs,
                    revision_hours_per_week=revision_hrs,
                    effective_course_hours_per_week=effective_course_hrs,
                    total_remaining_hours=total_remaining_hours,
                    estimated_weeks=est_weeks,
                    projected_completion_date=projected_end,
                    weekly_utilization_percent=utilization,
                    workload_label=_classify_workload(weekly_hrs),
                    course_steps=tuple(steps),
                    project_milestones=tuple(milestones),
                )
            )

        return WhatIfComparisonReport(
            student_id=student_id,
            domain_id=domain_id,
            current_weekly_hours=student.weekly_study_hours,
            scenarios=tuple(scenarios),
        )
