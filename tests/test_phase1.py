"""Phase 1 unit tests for configuration, domain registry, and SQLite persistence."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.config import load_config
from core.domains import DomainDefinition, get_domain, list_domains, register_domain
from database.db_manager import DatabaseError, DatabaseManager


EXPECTED_TABLES = {
    "students",
    "assessments",
    "assessment_answers",
    "student_skills",
    "courses",
    "roadmaps",
    "roadmap_items",
    "module_progress",
    "student_feedback",
    "replanning_history",
    "career_requirements",
    "revision_schedule",
    "learning_projects",
    "project_progress",
    "recommendation_feedback",
    "learning_milestones",
    "agent_execution_logs",
}


class TestConfigAndDomains(unittest.TestCase):
    """Verify core configuration and expandable domain registry."""

    def test_load_config_defaults(self) -> None:
        config = load_config()
        self.assertIn("LearnMate", config.app_name)
        self.assertTrue(config.schema_path.name == "schema.sql")
        self.assertGreater(config.watsonx_timeout_seconds, 0)

    def test_initial_domains_present(self) -> None:
        domain_ids = {d.domain_id for d in list_domains()}
        self.assertIn("frontend_development", domain_ids)
        self.assertIn("ui_ux_design", domain_ids)

        frontend = get_domain("frontend_development")
        self.assertIsNotNone(frontend)
        self.assertEqual(len(frontend.core_topics), 6)

        uiux = get_domain("ui_ux_design")
        self.assertIsNotNone(uiux)
        self.assertEqual(len(uiux.core_topics), 6)

    def test_domain_registry_is_expandable(self) -> None:
        custom_domain = DomainDefinition(
            domain_id="test_cloud_computing",
            display_name="Cloud Computing (Test)",
            description="Temporary test domain for extensibility check.",
            core_topics=("Cloud Basics",),
            target_roles=("Cloud Engineer",),
            is_active=False,
        )
        register_domain(custom_domain)
        fetched = get_domain("test_cloud_computing")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.display_name, "Cloud Computing (Test)")
        active_ids = {d.domain_id for d in list_domains(active_only=True)}
        self.assertNotIn("test_cloud_computing", active_ids)


class TestDatabaseManager(unittest.TestCase):
    """Verify SQLite schema initialization, constraints, and CRUD operations."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_learnmate.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_schema_creates_all_expected_tables(self) -> None:
        tables = set(self.db.list_tables())
        self.assertEqual(tables, EXPECTED_TABLES)
        self.assertTrue(self.db.health_check())

    def test_init_db_is_idempotent(self) -> None:
        self.db.init_db()
        tables = set(self.db.list_tables())
        self.assertEqual(tables, EXPECTED_TABLES)

    def test_create_and_fetch_student(self) -> None:
        student_id = self.db.create_student(
            full_name="Ananya Krishnan",
            email="Ananya@example.com",
            interests=["frontend_development", "ui_ux_design"],
            career_goal="Frontend Engineer",
            experience_level="beginner",
            weekly_study_hours=8.0,
            learning_preference="hands_on",
            preferred_language="ta",
        )
        self.assertGreater(student_id, 0)

        student = self.db.get_student_by_email("ananya@example.com")
        self.assertIsNotNone(student)
        self.assertEqual(student["full_name"], "Ananya Krishnan")
        self.assertEqual(student["preferred_language"], "ta")
        self.assertEqual(student["weekly_study_hours"], 8.0)

    def test_duplicate_email_raises_database_error(self) -> None:
        self.db.create_student(
            full_name="Student One",
            email="dup@example.com",
            interests=["frontend_development"],
        )
        with self.assertRaises(DatabaseError):
            self.db.create_student(
                full_name="Student Two",
                email="dup@example.com",
                interests=["ui_ux_design"],
            )

    def test_foreign_key_constraint_enforced(self) -> None:
        with self.assertRaises(DatabaseError):
            self.db.execute(
                "INSERT INTO assessments (student_id, domain_id) VALUES (?, ?);",
                (99999, "frontend_development"),
            )

    def test_invalid_student_input_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            self.db.create_student(
                full_name="   ",
                email="valid@example.com",
                interests=["frontend_development"],
            )
        with self.assertRaises(ValueError):
            self.db.create_student(
                full_name="Valid Name",
                email="invalid-email",
                interests=["frontend_development"],
            )


if __name__ == "__main__":
    unittest.main()
