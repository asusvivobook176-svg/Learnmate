"""Skill Gap Radar Agent comparing learner skills and overrides against career requirements."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from agents.intake_agent import IntakeAgent
from core.config import load_config
from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

OVERRIDE_LEVEL_TO_SCORE: Dict[str, float] = {
    "novice": 20.0,
    "beginner": 55.0,
    "intermediate": 78.0,
    "advanced": 92.0,
}


@dataclass(frozen=True)
class CareerRoleInfo:
    """Career role metadata and topic targets loaded from career_requirements.json."""

    role_id: str
    role_title: str
    domain_id: str
    description: str


@dataclass(frozen=True)
class RadarTopicComparison:
    """Comparison of learner's effective skill against a target career requirement."""

    topic: str
    domain_id: str
    required_level: str
    target_score: float
    importance_weight: float
    assessed_level: str
    assessed_score: float
    effective_level: str
    effective_score: float
    is_overridden: bool
    override_reason: str
    gap_delta: float
    status: str  # "Missing" | "Skill Gap" | "On Track" | "Exceeds Target"
    confidence_score: float
    recommended_courses: tuple[str, ...]


@dataclass(frozen=True)
class NextLearningStep:
    """Actionable next course step to close a prioritized skill gap."""

    topic: str
    course_id: str
    course_title: str
    difficulty: str
    duration_hours: float
    gap_delta: float
    reason: str


@dataclass(frozen=True)
class SkillGapRadarReport:
    """Full Skill Gap Radar analysis ready for interactive charts and recommendations."""

    student_id: int
    role_id: str
    role_title: str
    domain_id: str
    role_description: str
    overall_match_percent: float
    topic_comparisons: tuple[RadarTopicComparison, ...]
    existing_skills: tuple[str, ...]
    missing_skills: tuple[str, ...]
    gap_skills: tuple[str, ...]
    next_steps: tuple[NextLearningStep, ...]


class SkillGapAgent:
    """Evaluates skill gaps against career benchmarks and recommends next learning steps."""

    def __init__(
        self,
        db: DatabaseManager,
        requirements_path: Optional[Path] = None,
    ) -> None:
        self.db = db
        config = load_config()
        self.requirements_path = (
            Path(requirements_path)
            if requirements_path is not None
            else config.data_dir / "career_requirements.json"
        )
        self._roles_cache: Optional[List[Dict[str, object]]] = None
        self.sync_career_requirements()

    def _load_requirements_json(self) -> List[Dict[str, object]]:
        if self._roles_cache is not None:
            return self._roles_cache
        if not self.requirements_path.exists():
            raise FileNotFoundError(
                f"Career requirements file not found: {self.requirements_path}"
            )
        raw = json.loads(self.requirements_path.read_text(encoding="utf-8"))
        roles = raw.get("roles")
        if not isinstance(roles, list):
            raise ValueError("career_requirements.json must contain a 'roles' list.")
        self._roles_cache = roles
        return roles

    def sync_career_requirements(self) -> int:
        """Synchronize JSON career benchmarks into SQLite career_requirements table."""
        roles = self._load_requirements_json()
        count = 0
        for role in roles:
            role_id = str(role["role_id"])
            role_title = str(role["role_title"])
            domain_id = str(role["domain_id"])
            for req in role.get("requirements", []):
                self.db.upsert_career_requirement(
                    role_id=role_id,
                    role_title=role_title,
                    domain_id=domain_id,
                    topic=str(req["topic"]),
                    required_level=str(req["required_level"]),
                    minimum_score=float(req["minimum_score"]),
                    importance_weight=float(req.get("importance_weight", 1.0)),
                    description=str(req.get("description", "")),
                )
                count += 1
        return count

    def list_roles(self, domain_id: Optional[str] = None) -> List[CareerRoleInfo]:
        """Return available target career roles optionally filtered by domain."""
        roles = self._load_requirements_json()
        result = [
            CareerRoleInfo(
                role_id=str(r["role_id"]),
                role_title=str(r["role_title"]),
                domain_id=str(r["domain_id"]),
                description=str(r.get("description", "")),
            )
            for r in roles
        ]
        if domain_id:
            filtered = [r for r in result if r.domain_id == domain_id]
            return filtered or result
        return result

    def resolve_role_for_student(
        self,
        student_id: int,
        role_id: Optional[str] = None,
        domain_id: Optional[str] = None,
    ) -> CareerRoleInfo:
        """Select explicit role_id or infer best matching role from student's career_goal."""
        roles = self.list_roles()
        if role_id:
            for role in roles:
                if role.role_id == role_id:
                    return role
            raise ValueError(f"Unknown career role_id '{role_id}'.")

        student = IntakeAgent(self.db).get_student(student_id)
        goal_text = (student.career_goal if student else "").strip().lower()
        target_domain = domain_id or (
            student.interests[0] if (student and student.interests) else "frontend_development"
        )

        for role in roles:
            if goal_text and (
                role.role_title.lower() in goal_text or goal_text in role.role_title.lower()
            ):
                if domain_id is None or role.domain_id == target_domain:
                    return role

        domain_roles = [r for r in roles if r.domain_id == target_domain]
        if domain_roles:
            return domain_roles[0]
        return roles[0]

    def apply_skill_override(
        self,
        student_id: int,
        domain_id: str,
        topic: str,
        override_level: str,
        reason: str = "",
    ) -> None:
        """Allow human learner to adjust a topic's estimated level with rationale."""
        self.db.set_skill_override(
            student_id=student_id,
            domain_id=domain_id,
            topic=topic,
            override_level=override_level,
            reason=reason,
        )

    def clear_skill_override(self, student_id: int, domain_id: str, topic: str) -> None:
        """Restore assessment-derived topic level."""
        self.db.clear_skill_override(student_id=student_id, domain_id=domain_id, topic=topic)

    def analyze_radar(
        self,
        student_id: int,
        role_id: Optional[str] = None,
        domain_id: Optional[str] = None,
    ) -> SkillGapRadarReport:
        """Compare learner's current/overridden skills against target career requirements."""
        role = self.resolve_role_for_student(
            student_id=student_id, role_id=role_id, domain_id=domain_id
        )
        req_rows = self.db.list_career_requirements(role_id=role.role_id)
        if not req_rows:
            self.sync_career_requirements()
            req_rows = self.db.list_career_requirements(role_id=role.role_id)

        skill_rows = {
            str(s["topic"]): s
            for s in self.db.get_student_skills(student_id=student_id, domain_id=role.domain_id)
        }
        completed_ids = set(self.db.get_completed_course_ids(student_id))
        domain_courses = self.db.list_courses(domain_id=role.domain_id)

        courses_by_topic: Dict[str, List[Dict[str, object]]] = {}
        for course in domain_courses:
            courses_by_topic.setdefault(str(course["topic"]), []).append(course)

        comparisons: List[RadarTopicComparison] = []
        existing_skills: List[str] = []
        missing_skills: List[str] = []
        gap_skills: List[str] = []
        next_steps: List[NextLearningStep] = []

        weighted_achieved = 0.0
        weighted_target = 0.0

        for req in req_rows:
            topic = str(req["topic"])
            target_score = float(req["minimum_score"])
            weight = float(req["importance_weight"])
            required_level = str(req["required_level"])

            skill_row = skill_rows.get(topic)
            assessed_level = str(skill_row["estimated_level"]) if skill_row else "novice"
            assessed_score = float(skill_row["proficiency_score"]) if skill_row else 0.0
            confidence_score = float(skill_row.get("confidence_score") or 0.0) if skill_row else 0.0
            override_level = str(skill_row.get("manual_override_level") or "").strip().lower() if skill_row else ""
            override_reason = str(skill_row.get("override_reason") or "").strip() if skill_row else ""

            # Apply completed-course mastery boost (+10 per completed module in this topic, capped at 100)
            topic_courses = courses_by_topic.get(topic, [])
            completed_in_topic = sum(
                1 for c in topic_courses if str(c["course_id"]) in completed_ids
            )
            course_boost = min(20.0, completed_in_topic * 10.0)

            if override_level in OVERRIDE_LEVEL_TO_SCORE:
                is_overridden = True
                effective_level = override_level
                effective_score = max(OVERRIDE_LEVEL_TO_SCORE[override_level], min(100.0, assessed_score + course_boost))
            else:
                is_overridden = False
                effective_level = assessed_level
                effective_score = min(100.0, assessed_score + course_boost)

            gap_delta = round(max(0.0, target_score - effective_score), 1)
            weighted_achieved += min(effective_score, target_score) * weight
            weighted_target += target_score * weight

            if effective_score <= 25.0 and not skill_row and completed_in_topic == 0:
                status = "Missing"
                missing_skills.append(topic)
                gap_skills.append(topic)
            elif effective_score < target_score:
                status = "Missing" if effective_score == 0.0 else "Skill Gap"
                if effective_score == 0.0:
                    missing_skills.append(topic)
                else:
                    existing_skills.append(topic)
                gap_skills.append(topic)
            elif effective_score >= target_score + 10.0:
                status = "Exceeds Target"
                existing_skills.append(topic)
            else:
                status = "On Track"
                existing_skills.append(topic)

            uncompleted_topic_courses = [
                c for c in topic_courses if str(c["course_id"]) not in completed_ids
            ]
            recommended_labels = tuple(
                f"{c['course_id']}: {c['title']}" for c in uncompleted_topic_courses
            )

            comparisons.append(
                RadarTopicComparison(
                    topic=topic,
                    domain_id=role.domain_id,
                    required_level=required_level,
                    target_score=target_score,
                    importance_weight=weight,
                    assessed_level=assessed_level,
                    assessed_score=assessed_score,
                    effective_level=effective_level,
                    effective_score=round(effective_score, 1),
                    is_overridden=is_overridden,
                    override_reason=override_reason,
                    gap_delta=gap_delta,
                    status=status,
                    confidence_score=confidence_score,
                    recommended_courses=recommended_labels,
                )
            )

            if gap_delta > 0 and uncompleted_topic_courses:
                chosen = uncompleted_topic_courses[0]
                next_steps.append(
                    NextLearningStep(
                        topic=topic,
                        course_id=str(chosen["course_id"]),
                        course_title=str(chosen["title"]),
                        difficulty=str(chosen["difficulty"]),
                        duration_hours=float(chosen["duration_hours"]),
                        gap_delta=gap_delta,
                        reason=(
                            f"Closes a {gap_delta:.0f}% gap toward {role.role_title} target "
                            f"({target_score:.0f}% required, current {effective_score:.0f}%)."
                        ),
                    )
                )

        # Sort next steps by largest gap first
        next_steps.sort(key=lambda s: (-s.gap_delta, s.course_id))
        overall_match = round((weighted_achieved / weighted_target) * 100.0, 1) if weighted_target > 0 else 0.0

        logger.info(
            "SkillGapRadar student_id=%d role=%s match=%.1f%% gaps=%d",
            student_id,
            role.role_id,
            overall_match,
            len(gap_skills),
        )

        return SkillGapRadarReport(
            student_id=student_id,
            role_id=role.role_id,
            role_title=role.role_title,
            domain_id=role.domain_id,
            role_description=role.description,
            overall_match_percent=overall_match,
            topic_comparisons=tuple(comparisons),
            existing_skills=tuple(existing_skills),
            missing_skills=tuple(missing_skills),
            gap_skills=tuple(gap_skills),
            next_steps=tuple(next_steps),
        )
