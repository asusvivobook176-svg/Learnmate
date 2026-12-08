"""Programmatic Prerequisite Validation and Topological Ordering Engine."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence, Set

from core.logger import get_logger


logger = get_logger(__name__)

DIFFICULTY_RANK: Dict[str, int] = {
    "beginner": 1,
    "intermediate": 2,
    "advanced": 3,
}


class PrerequisiteError(Exception):
    """Base exception for prerequisite validation failures."""


class MissingPrerequisiteError(PrerequisiteError):
    """Raised when a course references a prerequisite not present in the catalog."""


class PrerequisiteCycleError(PrerequisiteError):
    """Raised when a circular prerequisite dependency is detected."""


class PrerequisiteOrderError(PrerequisiteError):
    """Raised when a planned sequence violates prerequisite ordering."""


@dataclass(frozen=True)
class CatalogCourse:
    """Normalized course representation used by the prerequisite engine and planner."""

    course_id: str
    title: str
    domain_id: str
    topic: str
    difficulty: str
    duration_hours: float
    prerequisites: tuple[str, ...]
    provider: str
    source_url: str
    learning_format: str
    description: str

    @classmethod
    def from_db_row(cls, row: Dict[str, object]) -> "CatalogCourse":
        raw_prereqs = row.get("prerequisites_json") or "[]"
        try:
            prereqs = tuple(str(x) for x in json.loads(str(raw_prereqs)))
        except (TypeError, json.JSONDecodeError):
            prereqs = ()

        return cls(
            course_id=str(row["course_id"]),
            title=str(row["title"]),
            domain_id=str(row["domain_id"]),
            topic=str(row["topic"]),
            difficulty=str(row["difficulty"]),
            duration_hours=float(row["duration_hours"]),
            prerequisites=prereqs,
            provider=str(row["provider"]),
            source_url=str(row["source_url"]),
            learning_format=str(row.get("learning_format") or "mixed"),
            description=str(row.get("description") or ""),
        )


class PrerequisiteEngine:
    """Validates prerequisite DAG integrity and resolves valid topological course orderings."""

    @staticmethod
    def validate_catalog(courses: Sequence[CatalogCourse]) -> None:
        """Verify all prerequisite references exist and form a cycle-free DAG."""
        by_id: Dict[str, CatalogCourse] = {c.course_id: c for c in courses}

        for course in courses:
            for prereq_id in course.prerequisites:
                if prereq_id not in by_id:
                    raise MissingPrerequisiteError(
                        f"Course '{course.course_id}' requires missing prerequisite '{prereq_id}'."
                    )
                if prereq_id == course.course_id:
                    raise PrerequisiteCycleError(
                        f"Course '{course.course_id}' cannot depend on itself."
                    )

        # Cycle detection via DFS 3-color marking (0=unvisited, 1=visiting, 2=visited)
        state: Dict[str, int] = {cid: 0 for cid in by_id}

        def dfs(cid: str) -> None:
            state[cid] = 1
            for prereq_id in by_id[cid].prerequisites:
                if state[prereq_id] == 1:
                    raise PrerequisiteCycleError(
                        f"Circular prerequisite detected involving '{cid}' and '{prereq_id}'."
                    )
                if state[prereq_id] == 0:
                    dfs(prereq_id)
            state[cid] = 2

        for course_id in by_id:
            if state[course_id] == 0:
                dfs(course_id)

    @classmethod
    def resolve_with_prerequisites(
        cls,
        target_course_ids: Iterable[str],
        catalog: Sequence[CatalogCourse],
        priority_scores: Dict[str, float] | None = None,
    ) -> List[CatalogCourse]:
        """Collect all transitive prerequisites and return a topologically ordered course list."""
        cls.validate_catalog(catalog)
        by_id: Dict[str, CatalogCourse] = {c.course_id: c for c in catalog}

        required_ids: Set[str] = set()
        stack = list(target_course_ids)
        while stack:
            cid = stack.pop()
            if cid not in by_id:
                raise MissingPrerequisiteError(f"Target course '{cid}' not found in catalog.")
            if cid in required_ids:
                continue
            required_ids.add(cid)
            for prereq_id in by_id[cid].prerequisites:
                if prereq_id not in required_ids:
                    stack.append(prereq_id)

        # Kahn's topological sort with deterministic priority tie-breaking
        in_degree: Dict[str, int] = {}
        dependents: Dict[str, List[str]] = {cid: [] for cid in required_ids}

        for cid in required_ids:
            prereqs = [p for p in by_id[cid].prerequisites if p in required_ids]
            in_degree[cid] = len(prereqs)
            for prereq_id in prereqs:
                dependents[prereq_id].append(cid)

        scores = priority_scores or {}

        def sort_key(cid: str) -> tuple[int, float, str]:
            course = by_id[cid]
            return (
                DIFFICULTY_RANK.get(course.difficulty, 2),
                -scores.get(cid, 0.0),
                cid,
            )

        ready = sorted([cid for cid, deg in in_degree.items() if deg == 0], key=sort_key)
        ordered: List[CatalogCourse] = []

        while ready:
            current_id = ready.pop(0)
            ordered.append(by_id[current_id])
            for dep_id in dependents[current_id]:
                in_degree[dep_id] -= 1
                if in_degree[dep_id] == 0:
                    ready.append(dep_id)
            ready.sort(key=sort_key)

        if len(ordered) != len(required_ids):
            raise PrerequisiteCycleError("Failed to topologically sort required courses due to cycle.")

        return ordered

    @staticmethod
    def validate_sequence(
        ordered_course_ids: Sequence[str],
        catalog: Sequence[CatalogCourse],
        already_completed_ids: Iterable[str] = (),
    ) -> bool:
        """Programmatically verify that every prerequisite appears before its dependent course."""
        by_id: Dict[str, CatalogCourse] = {c.course_id: c for c in catalog}
        satisfied: Set[str] = set(already_completed_ids)

        for cid in ordered_course_ids:
            if cid not in by_id:
                raise MissingPrerequisiteError(f"Unknown course '{cid}' in roadmap sequence.")
            missing = [p for p in by_id[cid].prerequisites if p not in satisfied]
            if missing:
                raise PrerequisiteOrderError(
                    f"Course '{cid}' scheduled before prerequisites: {missing}"
                )
            satisfied.add(cid)

        logger.debug("Validated prerequisite order for %d courses", len(ordered_course_ids))
        return True
