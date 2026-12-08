"""Phase 5 & 6 unit tests for CoachAgent, AnalyticsService, and OrchestrationStateMachine."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agents.coach_agent import CoachAgent
from agents.explainer_agent import ExplainerAgent
from agents.intake_agent import IntakeAgent
from agents.planner_agent import PlannerAgent
from core.analytics import AnalyticsService
from core.catalog_loader import sync_catalog_to_db
from database.db_manager import DatabaseManager
from services.ibm_iam import IBMIAMClient
from services.orchestrate_coordinator import OrchestrationStateMachine, WorkflowState
from services.watsonx_granite import WatsonxGraniteClient


class TestCoachAnalyticsAndOrchestrator(unittest.TestCase):
    """Verify difficulty detection, completed-module preservation, analytics, and state machine."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase5_6.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()
        sync_catalog_to_db(self.db)

        offline_granite = WatsonxGraniteClient(
            iam_client=IBMIAMClient(api_key=""),
            project_id="",
        )
        self.intake = IntakeAgent(self.db)
        self.planner = PlannerAgent(self.db)
        self.coach = CoachAgent(self.db, explainer=ExplainerAgent(offline_granite))
        self.analytics = AnalyticsService(self.db)
        self.orchestrator = OrchestrationStateMachine(self.db)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_coach_replanning_preserves_completed_modules(self) -> None:
        student = self.intake.register_or_update_student(
            full_name="Surya Prakash",
            email="surya@example.com",
            interests=["frontend_development"],
            career_goal="Frontend Developer",
            experience_level="beginner",
            weekly_study_hours=10.0,
            preferred_language="ta",
        )

        # Complete assessment records for state-machine verification
        self.db.upsert_student_skill(student.id, "frontend_development", "Semantic HTML & Accessibility", "beginner", 60.0, True)
        self.db.upsert_student_skill(student.id, "frontend_development", "CSS Layout & Responsive Design", "novice", 20.0, True)
        a_id = self.db.create_assessment(student.id, "frontend_development")
        self.db.complete_assessment(a_id, 40.0)

        initial_roadmap = self.planner.generate_roadmap(student.id, "frontend_development")

        # Mark FE-101 completed before triggering difficulty replanning on FE-102
        self.coach.update_module_status(
            student_id=student.id,
            course_id="FE-101",
            status="completed",
            hours_spent=6.0,
            roadmap_id=initial_roadmap.roadmap_id,
        )

        assessment, outcome = self.coach.submit_feedback_and_check_replan(
            student_id=student.id,
            domain_id="frontend_development",
            course_id="FE-102",
            difficulty_rating=5,
            pace_feedback="too_fast",
            needs_help=True,
            comments="Flexbox and Grid feel overwhelming at 10h/week.",
            module_status="needs_review",
            auto_replan=True,
        )

        self.assertTrue(assessment.difficulty_detected)
        self.assertEqual(assessment.recommended_pacing_mode, "reinforce")
        self.assertIsNotNone(outcome)
        self.assertIn("FE-101", outcome.preserved_course_ids)
        self.assertEqual(outcome.new_roadmap.version, 2)
        self.assertLess(outcome.new_roadmap.weekly_hours_budget, 10.0)

        # Verify FE-101 stayed completed and locked in new roadmap
        new_items = self.db.list_roadmap_items(outcome.new_roadmap.roadmap_id)
        fe101_row = next(r for r in new_items if r["course_id"] == "FE-101")
        self.assertEqual(int(fe101_row["is_locked_completed"]), 1)

        # Verify replanning history recorded with bilingual explanations
        history = self.db.list_replanning_history(student.id)
        self.assertEqual(len(history), 1)
        self.assertTrue(len(history[0]["explanation_en"]) > 10)
        self.assertTrue(len(history[0]["explanation_ta"]) > 10)

        # Verify analytics aggregation
        summary = self.analytics.get_student_analytics(student.id)
        self.assertEqual(summary.completed_modules, 1)
        self.assertEqual(summary.replanning_count, 1)
        self.assertEqual(summary.average_difficulty_rating, 5.0)

        # Verify state machine recognizes REPLANNING after high difficulty feedback
        status = self.orchestrator.evaluate_state(student.id, "frontend_development")
        self.assertEqual(status.current_state, WorkflowState.REPLANNING)
        spec = self.orchestrator.build_orchestrate_skill_spec()
        self.assertEqual(spec["openapi"], "3.0.3")


if __name__ == "__main__":
    unittest.main()
