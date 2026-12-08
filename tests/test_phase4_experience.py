"""Phase 4 unit tests for RecoveryAgent, RevisionAgent, ProjectAgent, and RoadmapSimulator."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from agents.intake_agent import IntakeAgent
from agents.planner_agent import PlannerAgent
from agents.project_agent import ProjectAgent
from agents.recovery_agent import RoadmapRecoveryAgent
from agents.revision_agent import RevisionAgent
from core.catalog_loader import sync_catalog_to_db
from core.simulator import RoadmapSimulator
from database.db_manager import DatabaseManager


class TestPhase4LearningExperience(unittest.TestCase):
    """Verify Recovery proposals, Spaced Revision retention, Projects, and What-If Simulator."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase4_exp.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
        self.db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        self.db.init_db()
        sync_catalog_to_db(self.db)

        self.intake = IntakeAgent(self.db)
        self.planner = PlannerAgent(self.db)
        self.recovery = RoadmapRecoveryAgent(self.db)
        self.revision = RevisionAgent(self.db)
        self.projects = ProjectAgent(self.db)
        self.simulator = RoadmapSimulator(self.db)

        self.student = self.intake.register_or_update_student(
            full_name="Deepak Sundaram",
            email="deepak@example.com",
            interests=["frontend_development", "ui_ux_design"],
            career_goal="Frontend Developer",
            experience_level="beginner",
            weekly_study_hours=8.0,
        )
        self.db.upsert_student_skill(
            self.student.id, "frontend_development", "Semantic HTML & Accessibility", "novice", 20.0, True
        )
        self.db.upsert_student_skill(
            self.student.id, "frontend_development", "CSS Layout & Responsive Design", "beginner", 55.0, True
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_recovery_agent_detects_overdue_and_supports_accept_reject(self) -> None:
        past_start = date.today() - timedelta(days=28)
        initial = self.planner.generate_roadmap(
            self.student.id, "frontend_development", start_date=past_start
        )
        self.db.upsert_module_progress(
            self.student.id, "FE-101", initial.roadmap_id, "completed", 100.0, 6.0
        )

        check = self.recovery.detect_recovery_needs(self.student.id, "frontend_development")
        self.assertTrue(check.needs_recovery)
        self.assertGreater(len(check.overdue_courses), 0)
        self.assertIn("FE-101", check.preserved_completed_courses)

        # Rejecting a proposal must keep initial roadmap active
        proposal_reject = self.recovery.propose_recovery_plan(
            self.student.id, "frontend_development"
        )
        active_before = self.db.get_active_roadmap(self.student.id, "frontend_development")
        self.assertEqual(int(active_before["id"]), initial.roadmap_id)

        self.recovery.reject_recovery_plan(
            self.student.id, proposal_reject.proposed_roadmap.roadmap_id
        )
        active_after_reject = self.db.get_active_roadmap(self.student.id, "frontend_development")
        self.assertEqual(int(active_after_reject["id"]), initial.roadmap_id)

        # Accepting a proposal promotes it cleanly and preserves FE-101
        proposal_accept = self.recovery.propose_recovery_plan(
            self.student.id, "frontend_development", available_weekly_hours=6.0
        )
        self.recovery.accept_recovery_plan(
            self.student.id, proposal_accept.proposed_roadmap.roadmap_id
        )
        active_after_accept = self.db.get_active_roadmap(self.student.id, "frontend_development")
        self.assertEqual(
            int(active_after_accept["id"]), proposal_accept.proposed_roadmap.roadmap_id
        )
        items = self.db.list_roadmap_items(int(active_after_accept["id"]))
        fe101 = next(i for i in items if i["course_id"] == "FE-101")
        self.assertEqual(int(fe101["is_locked_completed"]), 1)

    def test_revision_agent_spaced_schedule_and_retention_gain(self) -> None:
        added = self.revision.sync_revision_schedule(
            self.student.id, "frontend_development", reference_date=date(2026, 12, 1)
        )
        self.assertEqual(added, 2)

        summary = self.revision.get_retention_summary(
            self.student.id, "frontend_development", reference_date=date(2026, 12, 1)
        )
        self.assertEqual(summary.pending_count, 2)
        self.assertEqual(summary.due_now_count, 2)

        first_rev = summary.pending_items[0]
        questions = self.revision.build_revision_quiz(
            "frontend_development", str(first_rev["topic"]), num_questions=2
        )
        self.assertEqual(len(questions), 2)

        # Answer all correctly -> post_score 100%, positive delta, next stage 2 (+7d)
        result = self.revision.submit_revision_quiz(
            student_id=self.student.id,
            revision_id=int(first_rev["id"]),
            questions=questions,
            selected_answers={q.question_id: q.correct_option for q in questions},
            reference_date=date(2026, 12, 1),
        )
        self.assertEqual(result.post_score, 100.0)
        self.assertGreater(result.score_delta, 0.0)
        self.assertEqual(result.next_due_date, "2026-12-08")

        after = self.revision.get_retention_summary(self.student.id, "frontend_development")
        self.assertEqual(after.completed_count, 1)
        self.assertGreater(after.average_retention_gain, 0.0)

    def test_project_agent_progressive_recommendations_and_simulator_purity(self) -> None:
        # Initially starter PRJ-FE-01 requires FE-101 so locked; completing FE-101 unlocks it
        before_projects = self.projects.recommend_projects(self.student.id, "frontend_development")
        self.assertEqual(len(before_projects), 4)
        self.assertEqual(before_projects[0].complexity_level, "starter")
        self.assertFalse(before_projects[0].is_unlocked)

        self.db.upsert_module_progress(self.student.id, "FE-101", None, "completed", 100.0, 6.0)
        after_projects = self.projects.recommend_projects(self.student.id, "frontend_development")
        self.assertTrue(after_projects[0].is_unlocked)

        self.projects.update_project_status(
            self.student.id, "PRJ-FE-01", "completed", "Deployed accessible HTML portfolio"
        )
        completed_rows = self.db.list_project_progress(self.student.id)
        self.assertEqual(completed_rows[0]["status"], "completed")

        # Simulator runs side-by-side comparison without writing to roadmaps table
        roadmap_count_before = self.db.get_table_counts()["roadmaps"]
        sim_report = self.simulator.simulate_scenarios(
            student_id=self.student.id,
            domain_id="frontend_development",
            weekly_hours_options=[4.0, 12.0],
            include_revision_time=True,
        )
        roadmap_count_after = self.db.get_table_counts()["roadmaps"]
        self.assertEqual(roadmap_count_before, roadmap_count_after)
        self.assertEqual(len(sim_report.scenarios), 2)
        s_slow, s_fast = sim_report.scenarios
        self.assertGreaterEqual(s_slow.estimated_weeks, s_fast.estimated_weeks)
        self.assertGreater(len(s_slow.project_milestones), 0)


if __name__ == "__main__":
    unittest.main()
