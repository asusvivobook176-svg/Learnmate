"""Phase 2 unit tests for catalog loader, IntakeAgent, and AssessmentAgent."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agents.assessment_agent import QUESTIONS_PER_ASSESSMENT, AssessmentAgent
from agents.intake_agent import IntakeAgent, IntakeValidationError
from core.catalog_loader import load_courses_from_csv, sync_catalog_to_db
from database.db_manager import DatabaseManager


class TestCatalogLoader(unittest.TestCase):
    """Verify CSV course catalog validation and SQLite synchronization."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase2.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_load_courses_from_csv_and_sync(self) -> None:
        courses = load_courses_from_csv()
        self.assertEqual(len(courses), 16)

        fe_courses = [c for c in courses if c.domain_id == "frontend_development"]
        ux_courses = [c for c in courses if c.domain_id == "ui_ux_design"]
        self.assertEqual(len(fe_courses), 8)
        self.assertEqual(len(ux_courses), 8)

        sync_catalog_to_db(self.db)
        sync_catalog_to_db(self.db)  # Idempotency check
        stored = self.db.list_courses()
        self.assertEqual(len(stored), 16)


class TestIntakeAndAssessmentAgents(unittest.TestCase):
    """Verify student intake persistence and 6-question adaptive assessments."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase2_agents.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()
        self.intake = IntakeAgent(self.db)
        self.assessment = AssessmentAgent(self.db)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_intake_create_and_update_student(self) -> None:
        created = self.intake.register_or_update_student(
            full_name="Karthik Subramanian",
            email="karthik@example.com",
            interests=["frontend_development"],
            career_goal="Frontend Engineer",
            experience_level="beginner",
            weekly_study_hours=10.0,
            learning_preference="hands_on",
            preferred_language="ta",
        )
        self.assertEqual(created.full_name, "Karthik Subramanian")
        self.assertEqual(created.interests, ("frontend_development",))

        updated = self.intake.register_or_update_student(
            full_name="Karthik S.",
            email="karthik@example.com",
            interests=["frontend_development", "ui_ux_design"],
            career_goal="UI Engineer",
            experience_level="intermediate",
            weekly_study_hours=12.0,
            learning_preference="balanced",
            preferred_language="en",
        )
        self.assertEqual(updated.id, created.id)
        self.assertEqual(updated.full_name, "Karthik S.")
        self.assertEqual(updated.interests, ("frontend_development", "ui_ux_design"))

    def test_intake_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(IntakeValidationError):
            self.intake.register_or_update_student(
                full_name="Test Student",
                email="test@example.com",
                interests=["unknown_domain"],
                career_goal="Developer",
            )

        with self.assertRaises(IntakeValidationError):
            self.intake.register_or_update_student(
                full_name="Test Student",
                email="test@example.com",
                interests=["frontend_development"],
                career_goal="Developer",
                weekly_study_hours=0.0,
            )

    def test_adaptive_assessment_six_questions_and_skill_gaps(self) -> None:
        student = self.intake.register_or_update_student(
            full_name="Meena R",
            email="meena@example.com",
            interests=["frontend_development", "ui_ux_design"],
            career_goal="Product Engineer",
            experience_level="beginner",
            weekly_study_hours=8.0,
        )

        assessment_id = self.assessment.start_assessment(
            student_id=student.id,
            domain_id="frontend_development",
        )

        observed_difficulties = []
        final_summary = None

        # Alternate answers: Q1 correct (beginner->intermediate), Q2 wrong (intermediate->beginner), etc.
        for step in range(QUESTIONS_PER_ASSESSMENT):
            question = self.assessment.get_next_question(
                assessment_id=assessment_id,
                starting_experience=student.experience_level,
            )
            self.assertIsNotNone(question)
            observed_difficulties.append(question.difficulty)

            if step == 0:
                chosen = question.correct_option
            else:
                wrong_options = [opt for opt in question.options if opt != question.correct_option]
                chosen = wrong_options[0]

            _, summary = self.assessment.submit_answer(
                assessment_id=assessment_id,
                question=question,
                selected_option=chosen,
            )
            if step == QUESTIONS_PER_ASSESSMENT - 1:
                final_summary = summary
            else:
                self.assertIsNone(summary)

        # Q1 starts at beginner, correct -> Q2 adapts to intermediate, incorrect -> Q3 adapts back to beginner
        self.assertEqual(observed_difficulties[0], "beginner")
        self.assertEqual(observed_difficulties[1], "intermediate")
        self.assertEqual(observed_difficulties[2], "beginner")

        self.assertIsNotNone(final_summary)
        self.assertEqual(final_summary.total_questions, 6)
        self.assertEqual(final_summary.correct_count, 1)

        skills = self.db.get_student_skills(student.id, "frontend_development")
        self.assertEqual(len(skills), 6)
        self.assertTrue(all(int(s["has_skill_gap"]) == 1 for s in skills))

        # No 7th question should remain
        self.assertIsNone(
            self.assessment.get_next_question(
                assessment_id=assessment_id,
                starting_experience=student.experience_level,
            )
        )


if __name__ == "__main__":
    unittest.main()
