"""Skill Analyzer for computing topic-wise skill gaps and career readiness."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)


@dataclass(frozen=True)
class TopicGapDetail:
    """Skill gap analysis for a single domain topic."""

    topic: str
    estimated_level: str
    proficiency_score: float
    has_skill_gap: bool
    priority_rank: int


@dataclass(frozen=True)
class SkillGapReport:
    """Comprehensive skill gap and career readiness summary for a student & domain."""

    student_id: int
    domain_id: str
    domain_name: str
    assessed: bool
    average_proficiency: float
    completed_courses_count: int
    total_domain_courses: int
    career_readiness_score: float
    readiness_tier: str
    recommended_starting_difficulty: str
    topic_details: tuple[TopicGapDetail, ...]
    gap_topics: tuple[str, ...]
    strong_topics: tuple[str, ...]


def _classify_readiness_tier(score: float) -> str:
    if score >= 85.0:
        return "Career Ready"
    if score >= 65.0:
        return "Job-Ready Track"
    if score >= 40.0:
        return "Developing Foundations"
    return "Early Foundation"


class SkillAnalyzer:
    """Analyzes student assessment results and module completions to quantify skill gaps."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def analyze_domain(self, student_id: int, domain_id: str) -> SkillGapReport:
        """Compute topic-wise skill gaps and career readiness for a student and domain."""
        domain = get_domain(domain_id)
        domain_name = domain.display_name if domain else domain_id

        skill_rows = self.db.get_student_skills(student_id=student_id, domain_id=domain_id)
        domain_courses = self.db.list_courses(domain_id=domain_id)
        domain_course_ids = {str(c["course_id"]) for c in domain_courses}
        completed_ids = set(self.db.get_completed_course_ids(student_id))
        completed_in_domain = len(domain_course_ids & completed_ids)

        if not skill_rows:
            default_topics = domain.core_topics if domain else ()
            details = tuple(
                TopicGapDetail(
                    topic=t,
                    estimated_level="novice",
                    proficiency_score=0.0,
                    has_skill_gap=True,
                    priority_rank=idx + 1,
                )
                for idx, t in enumerate(default_topics)
            )
            completion_ratio = (
                (completed_in_domain / len(domain_courses)) * 100.0 if domain_courses else 0.0
            )
            readiness = round(0.35 * completion_ratio, 2)
            return SkillGapReport(
                student_id=student_id,
                domain_id=domain_id,
                domain_name=domain_name,
                assessed=False,
                average_proficiency=0.0,
                completed_courses_count=completed_in_domain,
                total_domain_courses=len(domain_courses),
                career_readiness_score=readiness,
                readiness_tier=_classify_readiness_tier(readiness),
                recommended_starting_difficulty="beginner",
                topic_details=details,
                gap_topics=tuple(default_topics),
                strong_topics=(),
            )

        sorted_rows = sorted(
            skill_rows, key=lambda r: (float(r["proficiency_score"]), str(r["topic"]))
        )
        details_list: List[TopicGapDetail] = []
        gap_topics: List[str] = []
        strong_topics: List[str] = []

        for rank, row in enumerate(sorted_rows, start=1):
            topic = str(row["topic"])
            score = float(row["proficiency_score"])
            level = str(row["estimated_level"])
            has_gap = bool(int(row["has_skill_gap"]))
            details_list.append(
                TopicGapDetail(
                    topic=topic,
                    estimated_level=level,
                    proficiency_score=score,
                    has_skill_gap=has_gap,
                    priority_rank=rank,
                )
            )
            if has_gap:
                gap_topics.append(topic)
            else:
                strong_topics.append(topic)

        avg_proficiency = round(
            sum(d.proficiency_score for d in details_list) / len(details_list), 2
        )
        completion_pct = (
            (completed_in_domain / len(domain_courses)) * 100.0 if domain_courses else 0.0
        )
        # Weighted career readiness: 65% assessed topic proficiency + 35% course completion
        career_readiness = round(0.65 * avg_proficiency + 0.35 * completion_pct, 2)

        if avg_proficiency >= 75.0:
            starting_diff = "advanced"
        elif avg_proficiency >= 45.0:
            starting_diff = "intermediate"
        else:
            starting_diff = "beginner"

        logger.info(
            "Analyzed skills for student_id=%d domain=%s readiness=%.2f gaps=%d",
            student_id,
            domain_id,
            career_readiness,
            len(gap_topics),
        )

        return SkillGapReport(
            student_id=student_id,
            domain_id=domain_id,
            domain_name=domain_name,
            assessed=True,
            average_proficiency=avg_proficiency,
            completed_courses_count=completed_in_domain,
            total_domain_courses=len(domain_courses),
            career_readiness_score=career_readiness,
            readiness_tier=_classify_readiness_tier(career_readiness),
            recommended_starting_difficulty=starting_diff,
            topic_details=tuple(details_list),
            gap_topics=tuple(gap_topics),
            strong_topics=tuple(strong_topics),
        )
