"""Tests for Phase 2 architecture: non-destructive migrations, auth, isolation, and orchestrator logs."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.auth import (
    AuthenticationError,
    AuthService,
    LegacyAccountActivationRequired,
    assert_student_access,
)
from database.db_manager import DatabaseManager
from services.orchestrate_coordinator import (
    OrchestrationStateMachine,
    WatsonxOrchestrateClient,
    WorkflowState,
)


LEGACY_PHASE1_SQL = """
PRAGMA foreign_keys = ON;
CREATE TABLE students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    interests_json TEXT NOT NULL DEFAULT '[]',
    career_goal TEXT NOT NULL DEFAULT '',
    experience_level TEXT NOT NULL DEFAULT 'beginner',
    weekly_study_hours REAL NOT NULL DEFAULT 6.0,
    learning_preference TEXT NOT NULL DEFAULT 'balanced',
    preferred_language TEXT NOT NULL DEFAULT 'en',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE student_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    domain_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    estimated_level TEXT NOT NULL,
    proficiency_score REAL NOT NULL DEFAULT 0.0,
    has_skill_gap INTEGER NOT NULL DEFAULT 1,
    assessed_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (student_id, domain_id, topic),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);
INSERT INTO students (full_name, email, interests_json, career_goal)
VALUES ('Legacy Learner', 'legacy@example.com', '["frontend_development"]', 'Frontend Developer');
INSERT INTO student_skills (student_id, domain_id, topic, estimated_level, proficiency_score, has_skill_gap)
VALUES (1, 'frontend_development', 'Semantic HTML & Accessibility', 'beginner', 60.0, 1);
"""


class TestMigrationsAuthAndOrchestrator(unittest.TestCase):
    """Verify safe schema migrations, learner auth isolation, and orchestrator resilience."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_arch.db"
        self.schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_non_destructive_migration_preserves_existing_data(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(LEGACY_PHASE1_SQL)
        conn.commit()
        conn.close()

        db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        db.init_db()
        db.init_db()  # Idempotency check

        student = db.get_student_by_email("legacy@example.com")
        self.assertIsNotNone(student)
        self.assertEqual(student["full_name"], "Legacy Learner")
        self.assertIn("password_hash", student)
        self.assertIn("study_streak_days", student)

        skills = db.get_student_skills(int(student["id"]))
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["topic"], "Semantic HTML & Accessibility")
        self.assertIn("agent_execution_logs", set(db.list_tables()))

    def test_auth_registration_login_legacy_activation_and_isolation(self) -> None:
        db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        db.init_db()
        auth = AuthService(db)

        learner = auth.register_learner(
            full_name="Nadia R",
            email="nadia@example.com",
            password="secure-password",
            interests=["frontend_development"],
            career_goal="Frontend Developer",
        )
        self.assertGreater(learner.id, 0)

        signed_in = auth.authenticate("nadia@example.com", "secure-password")
        self.assertEqual(signed_in.id, learner.id)

        with self.assertRaises(AuthenticationError):
            auth.authenticate("nadia@example.com", "wrong-password")

        with self.assertRaises(PermissionError):
            assert_student_access(authenticated_student_id=learner.id, target_student_id=learner.id + 1)

        # Legacy student without password triggers activation flow
        legacy_id = db.create_student(
            full_name="PreAuth User",
            email="preauth@example.com",
            interests=["ui_ux_design"],
            career_goal="UI/UX Designer",
        )
        with self.assertRaises(LegacyAccountActivationRequired):
            auth.authenticate("preauth@example.com", "anything")

        activated = auth.activate_legacy_account("preauth@example.com", "new-secret-123")
        self.assertEqual(activated.id, legacy_id)
        self.assertEqual(
            auth.authenticate("preauth@example.com", "new-secret-123").id,
            legacy_id,
        )

    @patch("services.orchestrate_coordinator.requests")
    def test_orchestrator_retries_deduplication_and_logging(self, mock_requests: MagicMock) -> None:
        db = DatabaseManager(db_path=self.db_path, schema_path=self.schema_path)
        db.init_db()
        auth = AuthService(db)
        learner = auth.register_learner(
            full_name="Vikram S",
            email="vikram@example.com",
            password="password123",
            interests=["frontend_development"],
            career_goal="Frontend Engineer",
        )

        # Simulate transient 503 followed by 200 success from watsonx Orchestrate
        resp_503 = MagicMock(status_code=503)
        resp_200 = MagicMock(status_code=200)
        resp_200.json.return_value = {"run_id": "orch-run-1"}
        mock_requests.post.side_effect = [resp_503, resp_200]

        client = WatsonxOrchestrateClient(
            base_url="https://orchestrate.example.com",
            api_key="orch-key",
            max_retries=2,
        )
        orchestrator = OrchestrationStateMachine(db, orchestrate_client=client)

        first = orchestrator.execute_agent_step(
            student_id=learner.id,
            agent_name="PlannerAgent",
            workflow_state=WorkflowState.PLANNING,
            skill_name="generateLearningRoadmap",
            payload={"student_id": learner.id, "domain_id": "frontend_development"},
            local_handler=lambda: {"ok": True},
            dedupe_window_seconds=10,
        )
        self.assertEqual(first.execution_mode, "watsonx_orchestrate")
        self.assertEqual(first.retry_count, 1)
        self.assertFalse(first.deduplicated)

        # Second identical call within dedupe window should deduplicate cleanly
        second = orchestrator.execute_agent_step(
            student_id=learner.id,
            agent_name="PlannerAgent",
            workflow_state=WorkflowState.PLANNING,
            skill_name="generateLearningRoadmap",
            payload={"student_id": learner.id, "domain_id": "frontend_development"},
            local_handler=lambda: {"ok": True},
            dedupe_window_seconds=10,
        )
        self.assertTrue(second.deduplicated)

        logs = db.list_agent_executions(student_id=learner.id)
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0]["status"], "deduplicated")
        self.assertEqual(logs[1]["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
