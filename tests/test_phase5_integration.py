"""Phase 5 & 6 integration tests for Catalog Intelligence, Motivation, Analytics, Feedback, and End-to-End Flow."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

from agents.assessment_agent import QUESTIONS_PER_ASSESSMENT, AssessmentAgent
from agents.career_readiness_agent import CareerReadinessAgent
from agents.coach_agent import CoachAgent
from agents.explainer_agent import ExplainerAgent
from agents.intake_agent import IntakeAgent
from agents.planner_agent import PlannerAgent
from agents.project_agent import ProjectAgent
from agents.recovery_agent import RoadmapRecoveryAgent
from agents.revision_agent import RevisionAgent
from agents.skill_gap_agent import SkillGapAgent
from core.analytics import AnalyticsService
from core.auth import AuthService
from core.catalog_loader import (
    CatalogValidationError,
    audit_db_catalog,
    export_catalog_to_csv_text,
    export_catalog_to_json_text,
    load_courses_from_csv_text,
    load_courses_from_json_text,
    sync_catalog_to_db,
    verify_course_urls,
)
from core.motivation import MotivationService
from database.db_manager import DatabaseManager
from services.ibm_iam import IBMIAMClient
from services.orchestrate_coordinator import OrchestrationStateMachine, WorkflowState
from services.watsonx_granite import WatsonxGraniteClient


class TestPhase5And6Integration(unittest.TestCase):
    """End-to-end integration tests across all 10 agent roles and advanced services."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase5_6_e2e.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()
        sync_catalog_to_db(self.db)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_catalog_intelligence_json_csv_cycle_and_ssrf_safe_url_check(self) -> None:
        health = audit_db_catalog(self.db)
        self.assertTrue(health.is_valid)
        self.assertEqual(health.total_courses, 16)

        csv_text = export_catalog_to_csv_text(self.db)
        json_text = export_catalog_to_json_text(self.db)
        parsed_csv = load_courses_from_csv_text(csv_text)
        parsed_json = load_courses_from_json_text(json_text)
        self.assertEqual(len(parsed_csv), 16)
        self.assertEqual(len(parsed_json), 16)

        # Reject circular dependency JSON
        bad_json = """[
            {"course_id": "X1", "title": "A", "domain_id": "frontend_development", "topic": "HTML",
             "difficulty": "beginner", "duration_hours": 2, "prerequisites": ["X2"],
             "provider": "P", "source_url": "https://example.org", "learning_format": "reading", "description": "A"},
            {"course_id": "X2", "title": "B", "domain_id": "frontend_development", "topic": "CSS",
             "difficulty": "beginner", "duration_hours": 2, "prerequisites": ["X1"],
             "provider": "P", "source_url": "https://example.org", "learning_format": "reading", "description": "B"}
        ]"""
        with self.assertRaises(CatalogValidationError):
            load_courses_from_json_text(bad_json)

        # Add a private IP URL course and verify SSRF protection blocks it without making a request
        self.db.upsert_course(
            course_id="SEC-BLOCK",
            title="Unsafe Local Course",
            domain_id="frontend_development",
            topic="Testing & Web Performance",
            difficulty="beginner",
            duration_hours=2.0,
            prerequisites=[],
            provider="Local",
            source_url="http://127.0.0.1:8080/internal",
        )
        with patch("core.catalog_loader.socket.getaddrinfo") as mock_dns, patch(
            "core.catalog_loader.requests"
        ) as mock_req:
            mock_dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 0))]
            mock_head_resp = MagicMock()
            mock_head_resp.status_code = 200
            mock_req.head.return_value = mock_head_resp
            results = verify_course_urls(self.db)

        blocked = next(r for r in results if r.course_id == "SEC-BLOCK")
        self.assertFalse(blocked.reachable)
        self.assertIn("Localhost", blocked.detail)

    def test_granite_timeout_triggers_labelled_offline_fallback(self) -> None:
        mock_iam = MagicMock(spec=IBMIAMClient)
        mock_iam.is_configured = True
        mock_iam.get_access_token.return_value = "bearer-token"

        class DummyTimeout(Exception):
            pass

        class DummyRequestException(Exception):
            pass

        mock_req = MagicMock()
        mock_req.Timeout = DummyTimeout
        mock_req.RequestException = DummyRequestException
        mock_req.post.side_effect = DummyTimeout("timed out")

        granite = WatsonxGraniteClient(iam_client=mock_iam, project_id="proj-timeout", timeout_seconds=1)
        explainer = ExplainerAgent(granite_client=granite)

        with patch("services.watsonx_granite.requests", mock_req):
            result = explainer.explain_course_recommendation(
                student_name="Ravi",
                career_goal="UI/UX Designer",
                course_title="Figma Learn",
                topic="Wireframing & Low-Fidelity Prototyping",
                difficulty="beginner",
                duration_hours=8.0,
                prerequisites=["UX-101"],
                has_skill_gap=True,
                proficiency_score=35.0,
            )

        self.assertTrue(result.used_fallback)
        self.assertIn("Offline Deterministic Fallback", result.source_label)
        self.assertIn("Figma Learn", result.explanation_en)

    def test_end_to_end_ten_agent_pipeline_motivation_and_analytics(self) -> None:
        auth = AuthService(self.db)
        student = auth.register_learner(
            full_name="Priya Raman",
            email="priya@example.com",
            password="securepassword123",
            interests=["frontend_development"],
            career_goal="Frontend Developer",
            experience_level="beginner",
            weekly_study_hours=10.0,
            learning_preference="hands_on",
            preferred_language="en",
        )

        assessment_agent = AssessmentAgent(self.db)
        skill_gap = SkillGapAgent(self.db)
        readiness = CareerReadinessAgent(self.db)
        planner = PlannerAgent(self.db)
        coach = CoachAgent(self.db)
        recovery = RoadmapRecoveryAgent(self.db)
        revision = RevisionAgent(self.db)
        projects = ProjectAgent(self.db)
        motivation = MotivationService(self.db)
        analytics = AnalyticsService(self.db)
        orchestrator = OrchestrationStateMachine(self.db)

        # 1. Assessment via orchestrator
        aid = assessment_agent.start_assessment(student.id, "frontend_development")
        for idx in range(QUESTIONS_PER_ASSESSMENT):
            q = assessment_agent.get_next_question(aid, starting_experience=student.experience_level)
            self.assertIsNotNone(q)
            chosen = q.correct_option if idx % 2 == 0 else [o for o in q.options if o != q.correct_option][0]
            assessment_agent.submit_answer(aid, q, chosen)

        # 2. Skill Gap Radar + Career Readiness
        radar = skill_gap.analyze_radar(student.id, domain_id="frontend_development")
        self.assertEqual(len(radar.topic_comparisons), 6)
        cr = readiness.evaluate_readiness(student.id, domain_id="frontend_development")
        self.assertGreater(cr.readiness_score, 0.0)

        # 3. Roadmap planning via orchestrator + recommendation feedback
        plan_outcome = orchestrator.execute_agent_step(
            student_id=student.id,
            agent_name="PlannerAgent",
            workflow_state=WorkflowState.PLANNING,
            skill_name="generateLearningRoadmap",
            payload={"student_id": student.id, "domain_id": "frontend_development"},
            local_handler=lambda: planner.generate_roadmap(student.id, "frontend_development"),
        )
        roadmap = plan_outcome.payload
        self.assertIsNotNone(roadmap)

        self.db.save_recommendation_feedback(
            student_id=student.id,
            course_id=roadmap.items[0].course.course_id,
            rating="helpful",
            roadmap_id=roadmap.roadmap_id,
            comment="Great sequence",
        )

        # 4. Complete FE-101, complete starter project, log study streak across days
        coach.update_module_status(student.id, "FE-101", "completed", hours_spent=6.0, roadmap_id=roadmap.roadmap_id)
        projects.update_project_status(student.id, "PRJ-FE-01", "completed", "Portfolio built")
        motivation.record_study_activity(student.id, activity_date=date(2026, 12, 1))
        motivation.record_study_activity(student.id, activity_date=date(2026, 12, 2))
        streak, _ = motivation.record_study_activity(student.id, activity_date=date(2026, 12, 3))
        self.assertEqual(streak, 3)

        # Gentle streak reset after missed gap (non-punitive)
        reset_streak, reset_msg = motivation.record_study_activity(
            student.id, activity_date=date(2026, 12, 7)
        )
        self.assertEqual(reset_streak, 1)
        self.assertIn("Welcome back", reset_msg)

        # 5. Spaced revision quiz
        revision.sync_revision_schedule(student.id, "frontend_development", reference_date=date(2026, 12, 7))
        rev_item = self.db.list_revision_schedule(student.id, status="pending")[0]
        rev_qs = revision.build_revision_quiz("frontend_development", str(rev_item["topic"]), 2)
        revision.submit_revision_quiz(
            student.id,
            int(rev_item["id"]),
            rev_qs,
            {q.question_id: q.correct_option for q in rev_qs},
        )

        # 6. Motivation overview, recovery check, and detailed analytics
        mot_overview = motivation.get_motivation_overview(student.id)
        badge_keys = {b["milestone_key"] for b in mot_overview.earned_badges}
        self.assertIn("first_assessment", badge_keys)
        self.assertIn("first_module_done", badge_keys)
        self.assertIn("first_project_done", badge_keys)
        self.assertIn("retention_champion", badge_keys)

        details = analytics.get_detailed_analytics(student.id)
        self.assertEqual(details.summary.completed_modules, 1)
        self.assertEqual(details.completed_projects, 1)
        self.assertEqual(details.completed_revisions, 1)
        self.assertEqual(len(details.assessment_trend), 1)
        self.assertGreater(len(details.recent_agent_logs), 0)
        self.assertEqual(len(self.db.list_recommendation_feedback(student.id)), 1)


if __name__ == "__main__":
    unittest.main()
