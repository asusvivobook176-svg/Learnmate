"""Planner Agent for generating prerequisite-validated, explainable, weekly scheduled roadmaps."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Set

from agents.intake_agent import IntakeAgent, StudentProfile
from core.logger import get_logger
from core.prerequisite_engine import CatalogCourse, DIFFICULTY_RANK, PrerequisiteEngine
from core.skill_analyzer import SkillAnalyzer, SkillGapReport
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

OVERRIDE_TO_EFFECTIVE_SCORE: Dict[str, float] = {
    "novice": 20.0,
    "beginner": 55.0,
    "intermediate": 78.0,
    "advanced": 92.0,
}


@dataclass(frozen=True)
class PlannedCourseItem:
    """Single course step within a generated weekly roadmap."""

    course: CatalogCourse
    sequence_order: int
    scheduled_week: int
    is_locked_completed: bool
    rationale_en: str
    rationale_ta: str
    due_date: Optional[str] = None
    satisfies_prereqs_for: tuple[str, ...] = ()
    postponed_reason: str = ""


@dataclass(frozen=True)
class PostponedCourseNote:
    """Explanation for why a catalog course in the domain was skipped or deferred."""

    course_id: str
    title: str
    topic: str
    reason: str


@dataclass(frozen=True)
class GeneratedRoadmap:
    """Persisted personalized roadmap returned by PlannerAgent."""

    roadmap_id: int
    student_id: int
    domain_id: str
    version: int
    total_hours: float
    estimated_weeks: int
    weekly_hours_budget: float
    summary_explanation: str
    items: tuple[PlannedCourseItem, ...]
    skill_report: SkillGapReport
    target_completion_date: Optional[str] = None
    acceptance_status: str = "accepted"
    postponed_courses: tuple[PostponedCourseNote, ...] = ()


class PlannerError(Exception):
    """Raised when a valid course pathway cannot be constructed."""


class PlannerAgent:
    """Reads catalog courses, validates prerequisites, explains choices, and schedules weekly plans."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)
        self.skill_analyzer = SkillAnalyzer(db)

    @staticmethod
    def _score_course_relevance(
        course: CatalogCourse,
        student: StudentProfile,
        gap_topics: Set[str],
        topic_scores: Dict[str, float],
        pacing_mode: str,
    ) -> float:
        """Compute deterministic relevance score prioritizing skill gaps and learning preferences."""
        score = 10.0
        if course.topic in gap_topics:
            gap_severity = max(0.0, 100.0 - topic_scores.get(course.topic, 0.0))
            score += 50.0 + (gap_severity * 0.4)

        if student.learning_preference != "balanced":
            if course.learning_format == student.learning_preference:
                score += 15.0
        else:
            score += 5.0

        exp_rank = DIFFICULTY_RANK.get(student.experience_level, 1)
        course_rank = DIFFICULTY_RANK.get(course.difficulty, 2)
        if pacing_mode == "reinforce" and course_rank <= 2:
            score += 20.0
        elif course_rank <= exp_rank + 1:
            score += 10.0

        return score

    @staticmethod
    def _default_item_rationales(
        course: CatalogCourse,
        gap_topics: Set[str],
        is_completed: bool,
        unlocks: Sequence[str] = (),
        career_goal: str = "",
        postponed_context: str = "",
    ) -> tuple[str, str]:
        unlock_text = f" Unlocks {', '.join(unlocks)}." if unlocks else ""
        goal_text = f" Supports your {career_goal} goal." if career_goal else ""
        if is_completed:
            return (
                f"Completed module preserved in your pathway ({course.topic}).{unlock_text}",
                f"முடிக்கப்பட்ட பாடம் உங்கள் கற்றல் பாதையில் பாதுகாக்கப்பட்டுள்ளது ({course.topic}).",
            )
        if course.topic in gap_topics:
            return (
                f"Selected to close your {course.topic} skill gap ({course.difficulty}, {course.duration_hours:.0f}h).{unlock_text}{goal_text} {postponed_context}".strip(),
                f"{course.topic} திறன் இடைவெளியை நிரப்ப பரிந்துரைக்கப்படுகிறது ({course.difficulty} நிலை, {course.duration_hours:.0f} மணி நேரம்).",
            )
        return (
            f"Builds advanced readiness in {course.topic} after satisfying prerequisites.{unlock_text}{goal_text} {postponed_context}".strip(),
            f"தேவையான அடிப்படை பாடங்களுக்குப் பிறகு {course.topic} திறனை வலுப்படுத்துகிறது.",
        )

    def _effective_topic_gaps_and_scores(
        self, student_id: int, domain_id: str, skill_report: SkillGapReport
    ) -> tuple[Set[str], Dict[str, float]]:
        """Respect learner manual skill overrides alongside assessed topic scores."""
        gap_topics = set(skill_report.gap_topics)
        topic_scores = {d.topic: d.proficiency_score for d in skill_report.topic_details}

        for row in self.db.get_student_skills(student_id=student_id, domain_id=domain_id):
            override_lvl = str(row.get("manual_override_level") or "").strip().lower()
            if override_lvl in OVERRIDE_TO_EFFECTIVE_SCORE:
                topic = str(row["topic"])
                eff = OVERRIDE_TO_EFFECTIVE_SCORE[override_lvl]
                topic_scores[topic] = max(eff, topic_scores.get(topic, 0.0))
                if override_lvl in ("novice", "beginner"):
                    gap_topics.add(topic)
                else:
                    gap_topics.discard(topic)
        return gap_topics, topic_scores

    def generate_roadmap(
        self,
        student_id: int,
        domain_id: str,
        pacing_mode: str = "standard",
        override_weekly_hours: Optional[float] = None,
        summary_note: str = "",
        start_date: Optional[date] = None,
        acceptance_status: str = "accepted",
        proposal_notes: str = "",
        supersede_existing: bool = True,
        roadmap_status: str = "active",
    ) -> GeneratedRoadmap:
        """Build, validate, explain, and persist a personalized weekly learning roadmap."""
        student = self.intake_agent.get_student(student_id)
        if student is None:
            raise PlannerError(f"Student id={student_id} not found.")

        course_rows = self.db.list_courses(domain_id=domain_id)
        if not course_rows:
            raise PlannerError(f"No catalog courses available for domain '{domain_id}'.")

        catalog = [CatalogCourse.from_db_row(row) for row in course_rows]
        PrerequisiteEngine.validate_catalog(catalog)

        skill_report = self.skill_analyzer.analyze_domain(student_id=student_id, domain_id=domain_id)
        gap_topics, topic_scores = self._effective_topic_gaps_and_scores(
            student_id=student_id, domain_id=domain_id, skill_report=skill_report
        )

        completed_ids = set(self.db.get_completed_course_ids(student_id))
        domain_course_ids = {c.course_id for c in catalog}
        completed_in_domain = sorted(completed_ids & domain_course_ids)

        # Effective weekly study hours based on profile or Coach/Recovery adaptation
        weekly_hours = float(override_weekly_hours or student.weekly_study_hours)
        if pacing_mode == "reinforce" and override_weekly_hours is None:
            weekly_hours = max(2.0, round(weekly_hours * 0.75, 1))
        elif pacing_mode == "accelerate" and override_weekly_hours is None:
            weekly_hours = min(40.0, round(weekly_hours * 1.15, 1))

        # Select target courses covering gap topics + already completed modules
        target_ids: List[str] = []
        priority_scores: Dict[str, float] = {}

        for course in catalog:
            priority_scores[course.course_id] = self._score_course_relevance(
                course=course,
                student=student,
                gap_topics=gap_topics,
                topic_scores=topic_scores,
                pacing_mode=pacing_mode,
            )
            if course.course_id in completed_ids:
                target_ids.append(course.course_id)
            elif course.topic in gap_topics:
                target_ids.append(course.course_id)
            elif course.difficulty == "advanced" and not gap_topics:
                target_ids.append(course.course_id)

        if not target_ids:
            target_ids = [c.course_id for c in catalog]

        ordered_courses = PrerequisiteEngine.resolve_with_prerequisites(
            target_course_ids=target_ids,
            catalog=catalog,
            priority_scores=priority_scores,
        )

        completed_courses = [c for c in ordered_courses if c.course_id in completed_ids]
        remaining_courses = [c for c in ordered_courses if c.course_id not in completed_ids]
        final_sequence = completed_courses + remaining_courses
        selected_ids = {c.course_id for c in final_sequence}

        PrerequisiteEngine.validate_sequence(
            [c.course_id for c in final_sequence],
            catalog=catalog,
        )

        # Build downstream dependency map: course_id -> list of dependent courses in catalog
        downstream_map: Dict[str, List[str]] = {c.course_id: [] for c in catalog}
        for c in catalog:
            for prereq_id in c.prerequisites:
                downstream_map.setdefault(prereq_id, []).append(c.course_id)

        # Explain skipped or deferred courses in the same domain
        postponed_notes: List[PostponedCourseNote] = []
        for course in catalog:
            if course.course_id not in selected_ids:
                t_score = topic_scores.get(course.topic, 0.0)
                if course.topic not in gap_topics and t_score >= 70.0:
                    reason = (
                        f"Skipped for now because your {course.topic} proficiency ({t_score:.0f}%) "
                        "already meets the readiness threshold."
                    )
                else:
                    reason = (
                        f"Postponed to keep weekly workload under {weekly_hours:.1f} hrs/wk while prioritizing "
                        "higher-priority skill gaps first."
                    )
                postponed_notes.append(
                    PostponedCourseNote(
                        course_id=course.course_id,
                        title=course.title,
                        topic=course.topic,
                        reason=reason,
                    )
                )

        default_postponed_text = (
            f"Deferred non-gap modules ({', '.join(p.course_id for p in postponed_notes[:2])}) to prioritize urgent gaps first."
            if postponed_notes
            else "All domain modules are accounted for in prerequisite order."
        )

        anchor_date = start_date or date.today()
        planned_items: List[PlannedCourseItem] = []
        sequence_order = 1

        for course in completed_courses:
            unlocks = tuple(downstream_map.get(course.course_id, []))
            rationale_en, rationale_ta = self._default_item_rationales(
                course=course,
                gap_topics=gap_topics,
                is_completed=True,
                unlocks=unlocks,
                career_goal=student.career_goal,
            )
            planned_items.append(
                PlannedCourseItem(
                    course=course,
                    sequence_order=sequence_order,
                    scheduled_week=0,
                    is_locked_completed=True,
                    rationale_en=rationale_en,
                    rationale_ta=rationale_ta,
                    due_date=None,
                    satisfies_prereqs_for=unlocks,
                    postponed_reason="",
                )
            )
            sequence_order += 1

        current_week = 1
        hours_in_current_week = 0.0
        for course in remaining_courses:
            if hours_in_current_week > 0 and (hours_in_current_week + course.duration_hours) > weekly_hours:
                current_week += 1
                hours_in_current_week = 0.0

            unlocks = tuple(downstream_map.get(course.course_id, []))
            due_dt = (anchor_date + timedelta(weeks=current_week)).isoformat()
            rationale_en, rationale_ta = self._default_item_rationales(
                course=course,
                gap_topics=gap_topics,
                is_completed=False,
                unlocks=unlocks,
                career_goal=student.career_goal,
                postponed_context=default_postponed_text,
            )
            planned_items.append(
                PlannedCourseItem(
                    course=course,
                    sequence_order=sequence_order,
                    scheduled_week=current_week,
                    is_locked_completed=False,
                    rationale_en=rationale_en,
                    rationale_ta=rationale_ta,
                    due_date=due_dt,
                    satisfies_prereqs_for=unlocks,
                    postponed_reason=default_postponed_text,
                )
            )
            hours_in_current_week += course.duration_hours
            sequence_order += 1

        remaining_hours = sum(c.duration_hours for c in remaining_courses)
        estimated_weeks = max(
            1,
            current_week if remaining_courses else math.ceil(remaining_hours / max(weekly_hours, 1.0)),
        )
        total_hours = sum(item.course.duration_hours for item in planned_items)
        target_completion_date = (anchor_date + timedelta(weeks=estimated_weeks)).isoformat()

        summary = summary_note.strip() or (
            f"Personalized {skill_report.domain_name} pathway with {len(planned_items)} courses "
            f"({len(completed_in_domain)} completed preserved, {len(remaining_courses)} upcoming, "
            f"{len(postponed_notes)} deferred/skipped) scheduled over ~{estimated_weeks} week(s) at {weekly_hours:.1f} hrs/week."
        )

        if supersede_existing:
            self.db.supersede_active_roadmaps(student_id=student_id, domain_id=domain_id)
        version = self.db.get_next_roadmap_version(student_id=student_id, domain_id=domain_id)
        roadmap_id = self.db.create_roadmap(
            student_id=student_id,
            domain_id=domain_id,
            version=version,
            total_hours=total_hours,
            estimated_weeks=estimated_weeks,
            summary_explanation=summary,
            target_completion_date=target_completion_date,
            acceptance_status=acceptance_status,
            proposal_notes=proposal_notes,
            status=roadmap_status,
        )

        existing_progress = {
            str(row["course_id"]): row for row in self.db.get_student_progress(student_id)
        }
        for item in planned_items:
            self.db.add_roadmap_item(
                roadmap_id=roadmap_id,
                course_id=item.course.course_id,
                sequence_order=item.sequence_order,
                scheduled_week=item.scheduled_week,
                rationale_en=item.rationale_en,
                rationale_ta=item.rationale_ta,
                is_locked_completed=item.is_locked_completed,
                due_date=item.due_date,
                satisfies_prereqs_for=item.satisfies_prereqs_for,
                postponed_reason=item.postponed_reason,
            )
            if item.course.course_id not in existing_progress and roadmap_status == "active":
                self.db.upsert_module_progress(
                    student_id=student_id,
                    course_id=item.course.course_id,
                    roadmap_id=roadmap_id,
                    status="not_started",
                    completion_percent=0.0,
                    hours_spent=0.0,
                )

        logger.info(
            "Generated roadmap id=%d v%d for student_id=%d domain=%s (%d items)",
            roadmap_id,
            version,
            student_id,
            domain_id,
            len(planned_items),
        )

        return GeneratedRoadmap(
            roadmap_id=roadmap_id,
            student_id=student_id,
            domain_id=domain_id,
            version=version,
            total_hours=total_hours,
            estimated_weeks=estimated_weeks,
            weekly_hours_budget=weekly_hours,
            summary_explanation=summary,
            items=tuple(planned_items),
            skill_report=skill_report,
            target_completion_date=target_completion_date,
            acceptance_status=acceptance_status,
            postponed_courses=tuple(postponed_notes),
        )
