"""Career Readiness Analyzer Agent evaluating demonstrated skills and evidence against career roles."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import List, Optional

from agents.skill_gap_agent import SkillGapAgent, SkillGapRadarReport
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)


@dataclass(frozen=True)
class TopicReadinessEvidence:
    """Evidence-backed readiness detail for a single required career topic."""

    topic: str
    target_score: float
    current_score: float
    required_level: str
    effective_level: str
    status: str
    completed_courses: tuple[str, ...]
    completed_projects: tuple[str, ...]
    evidence_summary: str


@dataclass(frozen=True)
class CareerReadinessReport:
    """Comprehensive career readiness evaluation with evidence and remaining learning items."""

    student_id: int
    role_id: str
    role_title: str
    domain_id: str
    role_description: str
    readiness_score: float
    readiness_tier: str
    skill_match_score: float
    practical_completion_bonus: float
    completed_courses_count: int
    total_domain_courses: int
    completed_projects_count: int
    topic_evidence: tuple[TopicReadinessEvidence, ...]
    remaining_to_learn: tuple[str, ...]
    strengths_summary: tuple[str, ...]
    radar_report: SkillGapRadarReport


def classify_career_tier(score: float) -> str:
    if score >= 85.0:
        return "Career Ready"
    if score >= 65.0:
        return "Job-Ready Track"
    if score >= 40.0:
        return "Developing Foundations"
    return "Early Foundation"


class CareerReadinessAgent:
    """Evaluates role readiness using skill assessments, overrides, courses, and projects."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.skill_gap_agent = SkillGapAgent(db)

    def evaluate_readiness(
        self,
        student_id: int,
        role_id: Optional[str] = None,
        domain_id: Optional[str] = None,
    ) -> CareerReadinessReport:
        """Analyze role readiness with explicit supporting evidence and remaining work."""
        radar = self.skill_gap_agent.analyze_radar(
            student_id=student_id, role_id=role_id, domain_id=domain_id
        )

        domain_courses = self.db.list_courses(domain_id=radar.domain_id)
        completed_course_ids = set(self.db.get_completed_course_ids(student_id))
        completed_domain_courses = [
            c for c in domain_courses if str(c["course_id"]) in completed_course_ids
        ]

        project_rows = self.db.list_project_progress(student_id)
        completed_projects = [
            p for p in project_rows
            if str(p["domain_id"]) == radar.domain_id and str(p["status"]) == "completed"
        ]
        all_domain_projects = {
            str(lp["project_id"]): lp
            for lp in self.db.list_learning_projects(domain_id=radar.domain_id)
        }

        evidence_list: List[TopicReadinessEvidence] = []
        remaining_items: List[str] = []
        strengths: List[str] = []

        for comp in radar.topic_comparisons:
            topic_completed_courses = tuple(
                f"{c['course_id']}: {c['title']}"
                for c in completed_domain_courses
                if str(c["topic"]) == comp.topic
            )
            topic_completed_projects = tuple(
                f"{p['project_id']}: {p['title']}"
                for p in completed_projects
                if comp.topic in json.loads(
                    str(all_domain_projects.get(str(p["project_id"]), {}).get("target_skills_json") or "[]")
                )
            )

            evidence_parts: List[str] = []
            if comp.assessed_score > 0:
                evidence_parts.append(
                    f"Assessed {comp.assessed_score:.0f}% ({comp.assessed_level})"
                )
            else:
                evidence_parts.append("Not yet assessed")
            if comp.is_overridden:
                evidence_parts.append(f"Learner override: {comp.effective_level}")
            if topic_completed_courses:
                evidence_parts.append(f"{len(topic_completed_courses)} course(s) completed")
            if topic_completed_projects:
                evidence_parts.append(f"{len(topic_completed_projects)} project(s) completed")

            evidence_list.append(
                TopicReadinessEvidence(
                    topic=comp.topic,
                    target_score=comp.target_score,
                    current_score=comp.effective_score,
                    required_level=comp.required_level,
                    effective_level=comp.effective_level,
                    status=comp.status,
                    completed_courses=topic_completed_courses,
                    completed_projects=topic_completed_projects,
                    evidence_summary="; ".join(evidence_parts),
                )
            )

            if comp.gap_delta > 0:
                suggested = (
                    f" Next recommended: {comp.recommended_courses[0]}."
                    if comp.recommended_courses
                    else ""
                )
                remaining_items.append(
                    f"{comp.topic}: currently {comp.effective_score:.0f}% vs {comp.target_score:.0f}% "
                    f"target ({comp.gap_delta:.0f}% remaining, {comp.required_level} level).{suggested}"
                )
            else:
                strengths.append(
                    f"{comp.topic}: {comp.effective_score:.0f}% meets/exceeds {comp.target_score:.0f}% target."
                )

        # Weighted readiness: 90% weighted skill benchmark match + up to 10% practical course/project proof
        course_ratio = (
            len(completed_domain_courses) / len(domain_courses) if domain_courses else 0.0
        )
        project_ratio = min(1.0, len(completed_projects) / 3.0)
        practical_bonus = round((course_ratio * 6.0) + (project_ratio * 4.0), 1)
        readiness_score = round(min(100.0, (radar.overall_match_percent * 0.9) + practical_bonus), 1)
        tier = classify_career_tier(readiness_score)

        logger.info(
            "CareerReadiness student_id=%d role=%s readiness=%.1f%% tier=%s",
            student_id,
            radar.role_id,
            readiness_score,
            tier,
        )

        return CareerReadinessReport(
            student_id=student_id,
            role_id=radar.role_id,
            role_title=radar.role_title,
            domain_id=radar.domain_id,
            role_description=radar.role_description,
            readiness_score=readiness_score,
            readiness_tier=tier,
            skill_match_score=radar.overall_match_percent,
            practical_completion_bonus=practical_bonus,
            completed_courses_count=len(completed_domain_courses),
            total_domain_courses=len(domain_courses),
            completed_projects_count=len(completed_projects),
            topic_evidence=tuple(evidence_list),
            remaining_to_learn=tuple(remaining_items),
            strengths_summary=tuple(strengths),
            radar_report=radar,
        )
