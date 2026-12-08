"""Project-Based Learning Agent recommending progressive skill-mapped mini-projects."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from core.config import load_config
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

COMPLEXITY_ORDER: Dict[str, int] = {
    "starter": 1,
    "intermediate": 2,
    "capstone": 3,
}
VALID_PROJECT_STATUSES = ("recommended", "in_progress", "completed")


@dataclass(frozen=True)
class ProjectRecommendation:
    """Mini-project mapped to learner skills, prerequisites, and completion status."""

    project_id: str
    title: str
    domain_id: str
    complexity_level: str
    target_skills: tuple[str, ...]
    prerequisite_courses: tuple[str, ...]
    missing_prerequisites: tuple[str, ...]
    is_unlocked: bool
    estimated_hours: float
    objectives: tuple[str, ...]
    expected_outcomes: tuple[str, ...]
    description: str
    status: str  # "recommended" | "in_progress" | "completed"
    submission_notes: str
    relevance_reason: str


class ProjectAgent:
    """Synchronizes projects.json and recommends progressive, skill-mapped mini-projects."""

    def __init__(
        self,
        db: DatabaseManager,
        projects_path: Optional[Path] = None,
    ) -> None:
        self.db = db
        config = load_config()
        self.projects_path = (
            Path(projects_path)
            if projects_path is not None
            else config.data_dir / "projects.json"
        )
        self.sync_projects_to_db()

    def sync_projects_to_db(self) -> int:
        """Load data/projects.json and upsert into learning_projects table."""
        if not self.projects_path.exists():
            raise FileNotFoundError(f"Projects catalog not found: {self.projects_path}")

        raw = json.loads(self.projects_path.read_text(encoding="utf-8"))
        projects = raw.get("projects")
        if not isinstance(projects, list):
            raise ValueError("projects.json must contain a 'projects' list.")

        for item in projects:
            self.db.upsert_learning_project(
                project_id=str(item["project_id"]),
                title=str(item["title"]),
                domain_id=str(item["domain_id"]),
                complexity_level=str(item["complexity_level"]),
                target_skills=[str(s) for s in item.get("target_skills", [])],
                prerequisite_courses=[str(c) for c in item.get("prerequisite_courses", [])],
                estimated_hours=float(item.get("estimated_hours", 4.0)),
                objectives=[str(o) for o in item.get("objectives", [])],
                expected_outcomes=[str(e) for e in item.get("expected_outcomes", [])],
                description=str(item.get("description", "")),
            )
        return len(projects)

    def recommend_projects(
        self, student_id: int, domain_id: Optional[str] = None
    ) -> List[ProjectRecommendation]:
        """Recommend progressive mini-projects based on completed modules and skill gaps."""
        projects = self.db.list_learning_projects(domain_id=domain_id)
        completed_courses = set(self.db.get_completed_course_ids(student_id))
        progress_map = {
            str(r["project_id"]): r for r in self.db.list_project_progress(student_id)
        }
        gap_topics = {
            str(s["topic"])
            for s in self.db.get_student_skills(student_id, domain_id)
            if int(s["has_skill_gap"]) == 1
        }

        recommendations: List[ProjectRecommendation] = []
        for row in projects:
            pid = str(row["project_id"])
            prereqs = tuple(str(x) for x in json.loads(str(row["prerequisite_courses_json"] or "[]")))
            skills = tuple(str(x) for x in json.loads(str(row["target_skills_json"] or "[]")))
            objectives = tuple(str(x) for x in json.loads(str(row["objectives_json"] or "[]")))
            outcomes = tuple(str(x) for x in json.loads(str(row["expected_outcomes_json"] or "[]")))

            missing_prereqs = tuple(c for c in prereqs if c not in completed_courses)
            is_unlocked = len(missing_prereqs) == 0

            prog = progress_map.get(pid)
            status = str(prog["status"]) if prog else "recommended"
            notes = str(prog.get("submission_notes") or "") if prog else ""

            matching_gaps = [t for t in skills if t in gap_topics]
            if status == "completed":
                reason = "Completed hands-on project strengthening your portfolio evidence."
            elif is_unlocked and matching_gaps:
                reason = f"Ready now — directly practices your gap skills ({', '.join(matching_gaps)})."
            elif is_unlocked:
                reason = "Prerequisites completed — ready to apply and solidify these skills."
            else:
                reason = f"Unlocks automatically after completing {', '.join(missing_prereqs)}."

            recommendations.append(
                ProjectRecommendation(
                    project_id=pid,
                    title=str(row["title"]),
                    domain_id=str(row["domain_id"]),
                    complexity_level=str(row["complexity_level"]),
                    target_skills=skills,
                    prerequisite_courses=prereqs,
                    missing_prerequisites=missing_prereqs,
                    is_unlocked=is_unlocked,
                    estimated_hours=float(row["estimated_hours"]),
                    objectives=objectives,
                    expected_outcomes=outcomes,
                    description=str(row.get("description") or ""),
                    status=status,
                    submission_notes=notes,
                    relevance_reason=reason,
                )
            )

        # Sort gradually by complexity level (starter -> intermediate -> capstone), unlocked first within same tier
        recommendations.sort(
            key=lambda p: (
                COMPLEXITY_ORDER.get(p.complexity_level, 2),
                0 if p.is_unlocked else 1,
                p.project_id,
            )
        )
        return recommendations

    def update_project_status(
        self,
        student_id: int,
        project_id: str,
        status: str,
        submission_notes: str = "",
    ) -> None:
        """Persist learner progress on a recommended mini-project."""
        if status not in VALID_PROJECT_STATUSES:
            raise ValueError(f"Invalid project status '{status}'.")
        self.db.upsert_project_progress(
            student_id=student_id,
            project_id=project_id,
            status=status,
            submission_notes=submission_notes,
        )
        logger.info(
            "Updated project progress student_id=%d project=%s status=%s",
            student_id,
            project_id,
            status,
        )
