"""Phase 3 unit tests for SkillAnalyzer, PrerequisiteEngine, and PlannerAgent."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agents.intake_agent import IntakeAgent
from agents.planner_agent import PlannerAgent
from core.catalog_loader import sync_catalog_to_db
from core.prerequisite_engine import (
    CatalogCourse,
    MissingPrerequisiteError,
    PrerequisiteCycleError,
    PrerequisiteEngine,
    PrerequisiteOrderError,
)
from core.skill_analyzer import SkillAnalyzer
from database.db_manager import DatabaseManager


def _make_course(course_id: str, prereqs: tuple[str, ...] = (), difficulty: str = "beginner") -> CatalogCourse:
    return CatalogCourse(
        course_id=course_id,
        title=f"Course {course_id}",
        domain_id="frontend_development",
        topic="Semantic HTML & Accessibility",
        difficulty=difficulty,
        duration_hours=6.0,
        prerequisites=prereqs,
        provider="TestProvider",
        source_url="https://web.dev/learn/html/",
        learning_format="reading",
        description="Test description",
    )


class TestPrerequisiteEngine(unittest.TestCase):
    """Verify DAG validation, cycle detection, and topological sorting."""

    def test_resolve_with_transitive_prerequisites(self) -> None:
        catalog = [
            _make_course("C3", prereqs=("C2",), difficulty="advanced"),
            _make_course("C1", prereqs=(), difficulty="beginner"),
            _make_course("C2", prereqs=("C1",), difficulty="intermediate"),
        ]
        ordered = PrerequisiteEngine.resolve_with_prerequisites(["C3"], catalog)
        ordered_ids = [c.course_id for c in ordered]
        self.assertEqual(ordered_ids, ["C1", "C2", "C3"])
        self.assertTrue(PrerequisiteEngine.validate_sequence(ordered_ids, catalog))

    def test_cycle_detection_raises_error(self) -> None:
        cyclic_catalog = [
            _make_course("A", prereqs=("B",)),
            _make_course("B", prereqs=("A",)),
        ]
        with self.assertRaises(PrerequisiteCycleError):
            PrerequisiteEngine.validate_catalog(cyclic_catalog)

    def test_missing_prerequisite_raises_error(self) -> None:
        broken_catalog = [_make_course("A", prereqs=("MISSING",))]
        with self.assertRaises(MissingPrerequisiteError):
            PrerequisiteEngine.validate_catalog(broken_catalog)

    def test_invalid_sequence_raises_order_error(self) -> None:
        catalog = [_make_course("C1"), _make_course("C2", prereqs=("C1",))]
        with self.assertRaises(PrerequisiteOrderError):
            PrerequisiteEngine.validate_sequence(["C2", "C1"], catalog)


class TestSkillAnalyzerAndPlanner(unittest.TestCase):
    """Verify skill gap ranking, career readiness, and weekly roadmap generation."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase3.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()
        sync_catalog_to_db(self.db)
        self.intake = IntakeAgent(self.db)
        self.analyzer = SkillAnalyzer(self.db)
        self.planner = PlannerAgent(self.db)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_planner_generates_prerequisite_valid_weekly_roadmap(self) -> None:
        student = self.intake.register_or_update_student(
            full_name="Arjun Vel",
            email="arjun@example.com",
            interests=["frontend_development"],
            career_goal="Frontend Developer",
            experience_level="beginner",
            weekly_study_hours=10.0,
        )

        # Simulate assessed skills with gaps in HTML & CSS
        self.db.upsert_student_skill(student.id, "frontend_development", "Semantic HTML & Accessibility", "novice", 20.0, True)
        self.db.upsert_student_skill(student.id, "frontend_development", "CSS Layout & Responsive Design", "beginner", 60.0, True)
        self.db.upsert_student_skill(student.id, "frontend_development", "JavaScript Fundamentals & DOM", "intermediate", 80.0, False)

        # Mark FE-101 already completed so planner must preserve it
        self.db.upsert_module_progress(student.id, "FE-101", None, "completed", 100.0, 6.0)

        roadmap = self.planner.generate_roadmap(student.id, "frontend_development")
        self.assertGreater(len(roadmap.items), 0)

        # Verify FE-101 is preserved and locked completed
        first_item = roadmap.items[0]
        self.assertEqual(first_item.course.course_id, "FE-101")
        self.assertTrue(first_item.is_locked_completed)
        self.assertEqual(first_item.scheduled_week, 0)

        # Verify programmatic prerequisite ordering across entire generated sequence
        catalog = [CatalogCourse.from_db_row(r) for r in self.db.list_courses("frontend_development")]
        ordered_ids = [item.course.course_id for item in roadmap.items]
        self.assertTrue(PrerequisiteEngine.validate_sequence(ordered_ids, catalog))

        report = self.analyzer.analyze_domain(student.id, "frontend_development")
        self.assertTrue(report.assessed)
        self.assertGreater(report.career_readiness_score, 0.0)


if __name__ == "__main__":
    unittest.main()
