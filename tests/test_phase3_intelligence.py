"""Phase 3 unit tests for SkillGapAgent, CareerReadinessAgent, anti-repeat AssessmentAgent, and Explainable Planner."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agents.assessment_agent import QUESTIONS_PER_ASSESSMENT, AssessmentAgent
from agents.career_readiness_agent import CareerReadinessAgent
from agents.explainer_agent import ExplainerAgent
from agents.intake_agent import IntakeAgent
from agents.planner_agent import PlannerAgent
from agents.project_agent import ProjectAgent
from agents.skill_gap_agent import SkillGapAgent
from core.catalog_loader import sync_catalog_to_db
from database.db_manager import DatabaseManager
from services.ibm_iam import IBMIAMClient
from services.watsonx_granite import WatsonxGraniteClient


class TestPhase3CoreIntelligence(unittest.TestCase):
    """Verify Skill Gap Radar, Career Readiness, Anti-Repeat Assessment, and 5-Part Explainability."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase3_intel.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()
        sync_catalog_to_db(self.db)
        self.intake = IntakeAgent(self.db)
        self.assessment = AssessmentAgent(self.db)
        self.skill_gap = SkillGapAgent(self.db)
        self.project_agent = ProjectAgent(self.db)
        self.readiness = CareerReadinessAgent(self.db)
        self.planner = PlannerAgent(self.db)

        self.student = self.intake.register_or_update_student(
            full_name="Ananya Krishnan",
            email="ananya@example.com",
            interests=["frontend_development"],
            career_goal="Frontend Developer",
            experience_level="beginner",
            weekly_study_hours=10.0,
            preferred_language="ta",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _run_full_assessment(self, pick_correct: bool = True) -> tuple[int, list[str]]:
        aid = self.assessment.start_assessment(self.student.id, "frontend_development")
        asked_ids: list[str] = []
        for _ in range(QUESTIONS_PER_ASSESSMENT):
            q = self.assessment.get_next_question(aid, starting_experience=self.student.experience_level)
            self.assertIsNotNone(q)
            asked_ids.append(q.question_id)
            chosen = q.correct_option if pick_correct else [o for o in q.options if o != q.correct_option][0]
            self.assessment.submit_answer(aid, q, chosen)
        return aid, asked_ids

    def test_anti_repeat_assessment_and_diagnostic_summary(self) -> None:
        aid1, first_qids = self._run_full_assessment(pick_correct=False)
        diag1 = self.assessment.get_diagnostic_summary(aid1)
        self.assertIsNotNone(diag1)
        self.assertEqual(len(diag1.weak_topics), 6)
        self.assertGreater(diag1.average_confidence, 0.0)

        # Second attempt should avoid repeating the exact same question_ids when alternatives exist
        aid2, second_qids = self._run_full_assessment(pick_correct=True)
        overlap = set(first_qids) & set(second_qids)
        self.assertEqual(len(overlap), 0, f"Unexpected repeated questions across attempts: {overlap}")

        diag2 = self.assessment.get_diagnostic_summary(aid2)
        self.assertIsNotNone(diag2)
        self.assertIn("Adaptive path:", diag2.narrative_summary)

    def test_skill_gap_radar_with_manual_override_and_career_readiness(self) -> None:
        self._run_full_assessment(pick_correct=False)
        radar_before = self.skill_gap.analyze_radar(self.student.id, role_id="frontend_developer")
        self.assertEqual(len(radar_before.topic_comparisons), 6)
        self.assertGreater(len(radar_before.gap_skills), 0)
        self.assertGreater(len(radar_before.next_steps), 0)

        # Apply human override and complete a course + starter project
        self.skill_gap.apply_skill_override(
            student_id=self.student.id,
            domain_id="frontend_development",
            topic="Semantic HTML & Accessibility",
            override_level="advanced",
            reason="Verified accessibility workshop project",
        )
        self.db.upsert_module_progress(self.student.id, "FE-101", None, "completed", 100.0, 6.0)
        self.project_agent.update_project_status(self.student.id, "PRJ-FE-01", "completed", "Done")

        radar_after = self.skill_gap.analyze_radar(self.student.id, role_id="frontend_developer")
        html_cmp = next(
            c for c in radar_after.topic_comparisons if c.topic == "Semantic HTML & Accessibility"
        )
        self.assertTrue(html_cmp.is_overridden)
        self.assertEqual(html_cmp.effective_level, "advanced")
        self.assertEqual(html_cmp.gap_delta, 0.0)

        readiness_report = self.readiness.evaluate_readiness(
            student_id=self.student.id, role_id="frontend_developer"
        )
        self.assertGreater(readiness_report.readiness_score, 0.0)
        self.assertEqual(readiness_report.completed_courses_count, 1)
        self.assertEqual(readiness_report.completed_projects_count, 1)
        self.assertTrue(len(readiness_report.remaining_to_learn) > 0)

        self.skill_gap.clear_skill_override(
            self.student.id, "frontend_development", "Semantic HTML & Accessibility"
        )
        radar_cleared = self.skill_gap.analyze_radar(self.student.id, role_id="frontend_developer")
        html_cleared = next(
            c for c in radar_cleared.topic_comparisons if c.topic == "Semantic HTML & Accessibility"
        )
        self.assertFalse(html_cleared.is_overridden)

    @patch("services.watsonx_granite.requests")
    def test_five_part_explainable_recommendation_and_postponed_courses(
        self, mock_requests: MagicMock
    ) -> None:
        # Mark HTML & CSS mastered so planner can skip/postpone non-gap modules cleanly
        self.db.upsert_student_skill(
            self.student.id, "frontend_development", "Semantic HTML & Accessibility", "advanced", 90.0, False
        )
        self.db.upsert_student_skill(
            self.student.id, "frontend_development", "CSS Layout & Responsive Design", "advanced", 90.0, False
        )
        self.db.upsert_student_skill(
            self.student.id, "frontend_development", "Component Architecture (React)", "novice", 20.0, True
        )

        roadmap = self.planner.generate_roadmap(self.student.id, "frontend_development")
        self.assertIsNotNone(roadmap.target_completion_date)
        self.assertGreater(len(roadmap.items), 0)
        # Verify due dates exist for upcoming items and downstream unlocks are tracked
        upcoming = [i for i in roadmap.items if not i.is_locked_completed]
        self.assertTrue(all(i.due_date is not None for i in upcoming))
        self.assertTrue(any(len(i.satisfies_prereqs_for) > 0 for i in roadmap.items))
        self.assertGreater(len(roadmap.postponed_courses), 0)

        # Verify 5-part ExplainerAgent with mocked IBM Granite
        mock_iam = MagicMock(spec=IBMIAMClient)
        mock_iam.is_configured = True
        mock_iam.get_access_token.return_value = "token-xyz"
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {
                    "generated_text": (
                        "EN: React was selected to close your component architecture gap and support Frontend Developer readiness.\n"
                        "TA: Frontend Developer இலக்கை அடைய React பாடம் தேர்ந்தெடுக்கப்பட்டது."
                    )
                }
            ]
        }
        mock_requests.post.return_value = mock_resp

        granite = WatsonxGraniteClient(iam_client=mock_iam, project_id="proj-1")
        explainer = ExplainerAgent(granite_client=granite)
        detailed = explainer.explain_course_recommendation_detailed(
            student_name=self.student.full_name,
            career_goal=self.student.career_goal,
            course_title="React Official Learn",
            topic="Component Architecture (React)",
            difficulty="advanced",
            duration_hours=14.0,
            prerequisites=["FE-103", "FE-202"],
            unlocks_courses=["FE-302"],
            has_skill_gap=True,
            proficiency_score=20.0,
            postponed_note="FE-201 deferred because accessibility baseline is strong.",
        )
        self.assertFalse(detailed.used_fallback)
        self.assertIn("React", detailed.why_selected)
        self.assertIn("20%", detailed.skill_gap_addressed)
        self.assertIn("FE-302", detailed.prerequisites_satisfied)
        self.assertIn("Frontend Developer", detailed.career_goal_alignment)
        self.assertIn("FE-201", detailed.postponed_comparison)


if __name__ == "__main__":
    unittest.main()
