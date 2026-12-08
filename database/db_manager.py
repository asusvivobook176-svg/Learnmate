"""SQLite database connection and persistence manager for LearnMate."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

from core.config import load_config
from core.logger import get_logger
from database.migrations import run_migrations


logger = get_logger(__name__)


class DatabaseError(Exception):
    """Raised when a SQLite operation fails."""


class DatabaseManager:
    """Manages SQLite connections, schema initialization, and parameterized queries."""

    def __init__(self, db_path: Optional[Path] = None, schema_path: Optional[Path] = None) -> None:
        config = load_config()
        self.db_path = Path(db_path) if db_path is not None else config.db_path
        self.schema_path = Path(schema_path) if schema_path is not None else config.schema_path

    @contextmanager
    def get_connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a SQLite connection with foreign keys enabled and automatic commit/rollback."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            if conn is not None:
                conn.rollback()
            logger.exception("SQLite error on %s: %s", self.db_path, exc)
            raise DatabaseError(f"Database operation failed: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    def init_db(self) -> None:
        """Initialize all SQLite tables and indexes from schema.sql."""
        if not self.schema_path.exists():
            raise FileNotFoundError(f"Schema file not found: {self.schema_path}")

        schema_sql = self.schema_path.read_text(encoding="utf-8")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0)
            conn.execute("PRAGMA foreign_keys = ON;")
            run_migrations(conn)
            conn.executescript(schema_sql)
            conn.commit()
            logger.info("SQLite database initialized at %s", self.db_path)
        except sqlite3.Error as exc:
            if conn is not None:
                conn.rollback()
            logger.exception("Failed to initialize SQLite schema: %s", exc)
            raise DatabaseError(f"Schema initialization failed: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    def execute(self, query: str, params: Sequence[Any] = ()) -> int:
        """Execute a parameterized INSERT/UPDATE/DELETE query and return lastrowid."""
        with self.get_connection() as conn:
            cursor = conn.execute(query, params)
            return int(cursor.lastrowid or 0)

    def fetch_one(self, query: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        """Execute a parameterized SELECT query and return a single row dict or None."""
        with self.get_connection() as conn:
            row = conn.execute(query, params).fetchone()
            return dict(row) if row is not None else None

    def fetch_all(self, query: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        """Execute a parameterized SELECT query and return a list of row dicts."""
        with self.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def list_tables(self) -> List[str]:
        """Return user-defined table names in the SQLite database."""
        rows = self.fetch_all(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        return [row["name"] for row in rows]

    def get_table_counts(self) -> Dict[str, int]:
        """Return row counts for every initialized table in the database."""
        counts: Dict[str, int] = {}
        for table_name in self.list_tables():
            # Table names come strictly from sqlite_master, not user input.
            row = self.fetch_one(f'SELECT COUNT(*) AS total FROM "{table_name}";')
            counts[table_name] = int(row["total"]) if row else 0
        return counts

    def health_check(self) -> bool:
        """Verify SQLite connectivity and schema availability."""
        try:
            row = self.fetch_one("SELECT 1 AS ok;")
            return bool(row and row.get("ok") == 1 and len(self.list_tables()) > 0)
        except DatabaseError:
            return False

    # --- Student Profile Helpers (foundation for Phase 2 Intake Agent) ---

    def create_student(
        self,
        full_name: str,
        email: str,
        interests: Sequence[str],
        career_goal: str = "",
        experience_level: str = "beginner",
        weekly_study_hours: float = 6.0,
        learning_preference: str = "balanced",
        preferred_language: str = "en",
    ) -> int:
        """Insert a new student profile and return the generated student ID."""
        clean_name = full_name.strip()
        clean_email = email.strip().lower()
        if not clean_name:
            raise ValueError("Student full name cannot be empty.")
        if not clean_email or "@" not in clean_email:
            raise ValueError("A valid student email address is required.")

        interests_json = json.dumps(list(interests))
        return self.execute(
            """
            INSERT INTO students (
                full_name, email, interests_json, career_goal,
                experience_level, weekly_study_hours, learning_preference, preferred_language
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                clean_name,
                clean_email,
                interests_json,
                career_goal.strip(),
                experience_level,
                float(weekly_study_hours),
                learning_preference,
                preferred_language,
            ),
        )

    def get_student_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Fetch a student profile by email address."""
        return self.fetch_one(
            "SELECT * FROM students WHERE email = ?;",
            (email.strip().lower(),),
        )

    def list_students(self) -> List[Dict[str, Any]]:
        """List all registered student profiles ordered by most recent."""
        return self.fetch_all(
            "SELECT * FROM students ORDER BY created_at DESC, id DESC;"
        )

    def get_student_by_id(self, student_id: int) -> Optional[Dict[str, Any]]:
        """Fetch a student profile by primary key ID."""
        return self.fetch_one(
            "SELECT * FROM students WHERE id = ?;",
            (int(student_id),),
        )

    def update_student(
        self,
        student_id: int,
        full_name: str,
        interests: Sequence[str],
        career_goal: str,
        experience_level: str,
        weekly_study_hours: float,
        learning_preference: str,
        preferred_language: str,
    ) -> None:
        """Update an existing student's profile details."""
        clean_name = full_name.strip()
        if not clean_name:
            raise ValueError("Student full name cannot be empty.")

        self.execute(
            """
            UPDATE students
            SET full_name = ?,
                interests_json = ?,
                career_goal = ?,
                experience_level = ?,
                weekly_study_hours = ?,
                learning_preference = ?,
                preferred_language = ?,
                updated_at = datetime('now')
            WHERE id = ?;
            """,
            (
                clean_name,
                json.dumps(list(interests)),
                career_goal.strip(),
                experience_level,
                float(weekly_study_hours),
                learning_preference,
                preferred_language,
                int(student_id),
            ),
        )

    # --- Course Catalog Helpers (Phase 2) ---

    def upsert_course(
        self,
        course_id: str,
        title: str,
        domain_id: str,
        topic: str,
        difficulty: str,
        duration_hours: float,
        prerequisites: Sequence[str],
        provider: str,
        source_url: str,
        learning_format: str = "mixed",
        description: str = "",
    ) -> None:
        """Insert or update a course record in SQLite."""
        self.execute(
            """
            INSERT INTO courses (
                course_id, title, domain_id, topic, difficulty,
                duration_hours, prerequisites_json, provider,
                source_url, learning_format, description, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(course_id) DO UPDATE SET
                title = excluded.title,
                domain_id = excluded.domain_id,
                topic = excluded.topic,
                difficulty = excluded.difficulty,
                duration_hours = excluded.duration_hours,
                prerequisites_json = excluded.prerequisites_json,
                provider = excluded.provider,
                source_url = excluded.source_url,
                learning_format = excluded.learning_format,
                description = excluded.description,
                updated_at = datetime('now');
            """,
            (
                course_id.strip(),
                title.strip(),
                domain_id.strip(),
                topic.strip(),
                difficulty.strip(),
                float(duration_hours),
                json.dumps(list(prerequisites)),
                provider.strip(),
                source_url.strip(),
                learning_format.strip(),
                description.strip(),
            ),
        )

    def list_courses(self, domain_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """List catalog courses optionally filtered by domain_id."""
        if domain_id:
            return self.fetch_all(
                "SELECT * FROM courses WHERE domain_id = ? ORDER BY course_id ASC;",
                (domain_id.strip(),),
            )
        return self.fetch_all("SELECT * FROM courses ORDER BY domain_id ASC, course_id ASC;")

    # --- Assessment & Skill Gap Helpers (Phase 2) ---

    def create_assessment(self, student_id: int, domain_id: str) -> int:
        """Start a new assessment session and return its ID."""
        return self.execute(
            """
            INSERT INTO assessments (student_id, domain_id, status)
            VALUES (?, ?, 'in_progress');
            """,
            (int(student_id), domain_id.strip()),
        )

    def save_assessment_answer(
        self,
        assessment_id: int,
        question_id: str,
        topic: str,
        difficulty: str,
        selected_option: str,
        is_correct: bool,
    ) -> int:
        """Persist a single adaptive question response."""
        return self.execute(
            """
            INSERT INTO assessment_answers (
                assessment_id, question_id, topic, difficulty, selected_option, is_correct
            )
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (
                int(assessment_id),
                question_id.strip(),
                topic.strip(),
                difficulty.strip(),
                selected_option,
                1 if is_correct else 0,
            ),
        )

    def complete_assessment(self, assessment_id: int, overall_score: float) -> None:
        """Mark an assessment session completed with its final percentage score."""
        self.execute(
            """
            UPDATE assessments
            SET status = 'completed',
                overall_score = ?,
                completed_at = datetime('now')
            WHERE id = ?;
            """,
            (round(float(overall_score), 2), int(assessment_id)),
        )

    def get_assessment(self, assessment_id: int) -> Optional[Dict[str, Any]]:
        """Fetch an assessment record by ID."""
        return self.fetch_one(
            "SELECT * FROM assessments WHERE id = ?;",
            (int(assessment_id),),
        )

    def list_assessment_answers(self, assessment_id: int) -> List[Dict[str, Any]]:
        """Fetch all answers recorded for an assessment session in order."""
        return self.fetch_all(
            "SELECT * FROM assessment_answers WHERE assessment_id = ? ORDER BY id ASC;",
            (int(assessment_id),),
        )

    def get_latest_assessment(
        self, student_id: int, domain_id: str, completed_only: bool = True
    ) -> Optional[Dict[str, Any]]:
        """Fetch the most recent assessment for a student and domain."""
        if completed_only:
            return self.fetch_one(
                """
                SELECT * FROM assessments
                WHERE student_id = ? AND domain_id = ? AND status = 'completed'
                ORDER BY id DESC LIMIT 1;
                """,
                (int(student_id), domain_id.strip()),
            )
        return self.fetch_one(
            """
            SELECT * FROM assessments
            WHERE student_id = ? AND domain_id = ?
            ORDER BY id DESC LIMIT 1;
            """,
            (int(student_id), domain_id.strip()),
        )

    def upsert_student_skill(
        self,
        student_id: int,
        domain_id: str,
        topic: str,
        estimated_level: str,
        proficiency_score: float,
        has_skill_gap: bool,
        confidence_score: Optional[float] = None,
    ) -> None:
        """Insert or update topic-wise skill assessment for a student (preserving manual override fields)."""
        conf = round(float(confidence_score if confidence_score is not None else proficiency_score), 2)
        self.execute(
            """
            INSERT INTO student_skills (
                student_id, domain_id, topic, estimated_level,
                proficiency_score, has_skill_gap, confidence_score, assessed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(student_id, domain_id, topic) DO UPDATE SET
                estimated_level = excluded.estimated_level,
                proficiency_score = excluded.proficiency_score,
                has_skill_gap = excluded.has_skill_gap,
                confidence_score = excluded.confidence_score,
                assessed_at = datetime('now');
            """,
            (
                int(student_id),
                domain_id.strip(),
                topic.strip(),
                estimated_level.strip(),
                round(float(proficiency_score), 2),
                1 if has_skill_gap else 0,
                conf,
            ),
        )

    def set_skill_override(
        self,
        student_id: int,
        domain_id: str,
        topic: str,
        override_level: str,
        reason: str = "",
    ) -> None:
        """Persist a learner's manual skill level override without losing assessed score."""
        valid_levels = ("novice", "beginner", "intermediate", "advanced")
        clean_level = override_level.strip().lower()
        if clean_level not in valid_levels:
            raise ValueError(f"Invalid override level '{override_level}'.")

        existing = self.fetch_one(
            "SELECT id FROM student_skills WHERE student_id = ? AND domain_id = ? AND topic = ?;",
            (int(student_id), domain_id.strip(), topic.strip()),
        )
        if existing is None:
            self.execute(
                """
                INSERT INTO student_skills (
                    student_id, domain_id, topic, estimated_level,
                    proficiency_score, has_skill_gap, manual_override_level,
                    override_reason, confidence_score, assessed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, datetime('now'));
                """,
                (
                    int(student_id),
                    domain_id.strip(),
                    topic.strip(),
                    clean_level,
                    0.0,
                    1 if clean_level in ("novice", "beginner") else 0,
                    clean_level,
                    reason.strip(),
                ),
            )
        else:
            self.execute(
                """
                UPDATE student_skills
                SET manual_override_level = ?,
                    override_reason = ?,
                    assessed_at = datetime('now')
                WHERE student_id = ? AND domain_id = ? AND topic = ?;
                """,
                (clean_level, reason.strip(), int(student_id), domain_id.strip(), topic.strip()),
            )

    def clear_skill_override(self, student_id: int, domain_id: str, topic: str) -> None:
        """Remove a manual skill override so assessment estimate is used directly."""
        self.execute(
            """
            UPDATE student_skills
            SET manual_override_level = NULL,
                override_reason = ''
            WHERE student_id = ? AND domain_id = ? AND topic = ?;
            """,
            (int(student_id), domain_id.strip(), topic.strip()),
        )

    def list_previously_asked_question_ids(
        self, student_id: int, domain_id: str, limit: int = 36
    ) -> List[str]:
        """Return recently answered question_ids for a student & domain to prevent repeats."""
        rows = self.fetch_all(
            """
            SELECT aa.question_id
            FROM assessment_answers aa
            JOIN assessments a ON a.id = aa.assessment_id
            WHERE a.student_id = ? AND a.domain_id = ?
            ORDER BY aa.id DESC
            LIMIT ?;
            """,
            (int(student_id), domain_id.strip(), int(limit)),
        )
        return [str(r["question_id"]) for r in rows]

    def list_student_assessments(
        self, student_id: int, domain_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """List completed assessments for a student ordered chronologically."""
        if domain_id:
            return self.fetch_all(
                """
                SELECT * FROM assessments
                WHERE student_id = ? AND domain_id = ? AND status = 'completed'
                ORDER BY id ASC;
                """,
                (int(student_id), domain_id.strip()),
            )
        return self.fetch_all(
            """
            SELECT * FROM assessments
            WHERE student_id = ? AND status = 'completed'
            ORDER BY id ASC;
            """,
            (int(student_id),),
        )

    def get_student_skills(
        self, student_id: int, domain_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Return topic-wise skill estimates for a student."""
        if domain_id:
            return self.fetch_all(
                """
                SELECT * FROM student_skills
                WHERE student_id = ? AND domain_id = ?
                ORDER BY proficiency_score ASC, topic ASC;
                """,
                (int(student_id), domain_id.strip()),
            )
        return self.fetch_all(
            """
            SELECT * FROM student_skills
            WHERE student_id = ?
            ORDER BY domain_id ASC, proficiency_score ASC, topic ASC;
            """,
            (int(student_id),),
        )

    # --- Roadmap & Weekly Schedule Helpers (Phase 3 & Phase 5) ---

    def supersede_active_roadmaps(self, student_id: int, domain_id: str) -> None:
        """Mark existing active roadmaps for a student and domain as superseded."""
        self.execute(
            """
            UPDATE roadmaps
            SET status = 'superseded'
            WHERE student_id = ? AND domain_id = ? AND status = 'active';
            """,
            (int(student_id), domain_id.strip()),
        )

    def get_next_roadmap_version(self, student_id: int, domain_id: str) -> int:
        """Return the next sequential roadmap version number for a student and domain."""
        row = self.fetch_one(
            """
            SELECT COALESCE(MAX(version), 0) AS max_ver
            FROM roadmaps
            WHERE student_id = ? AND domain_id = ?;
            """,
            (int(student_id), domain_id.strip()),
        )
        return int(row["max_ver"]) + 1 if row else 1

    def create_roadmap(
        self,
        student_id: int,
        domain_id: str,
        version: int,
        total_hours: float,
        estimated_weeks: int,
        summary_explanation: str = "",
        target_completion_date: Optional[str] = None,
        acceptance_status: str = "accepted",
        proposal_notes: str = "",
        status: str = "active",
    ) -> int:
        """Create a new roadmap record and return its ID."""
        return self.execute(
            """
            INSERT INTO roadmaps (
                student_id, domain_id, version, status,
                total_hours, estimated_weeks, summary_explanation,
                target_completion_date, acceptance_status, proposal_notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                int(student_id),
                domain_id.strip(),
                int(version),
                status.strip(),
                round(float(total_hours), 2),
                int(estimated_weeks),
                summary_explanation.strip(),
                target_completion_date,
                acceptance_status.strip(),
                proposal_notes.strip(),
            ),
        )

    def add_roadmap_item(
        self,
        roadmap_id: int,
        course_id: str,
        sequence_order: int,
        scheduled_week: int,
        rationale_en: str = "",
        rationale_ta: str = "",
        is_locked_completed: bool = False,
        due_date: Optional[str] = None,
        satisfies_prereqs_for: Sequence[str] = (),
        postponed_reason: str = "",
    ) -> int:
        """Insert a single ordered course step into roadmap_items."""
        return self.execute(
            """
            INSERT INTO roadmap_items (
                roadmap_id, course_id, sequence_order, scheduled_week,
                due_date, rationale_en, rationale_ta,
                satisfies_prereqs_for_json, postponed_reason, is_locked_completed
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                int(roadmap_id),
                course_id.strip(),
                int(sequence_order),
                int(scheduled_week),
                due_date,
                rationale_en.strip(),
                rationale_ta.strip(),
                json.dumps(list(satisfies_prereqs_for)),
                postponed_reason.strip(),
                1 if is_locked_completed else 0,
            ),
        )

    def update_roadmap_item_explanations(
        self,
        item_id: int,
        rationale_en: str,
        rationale_ta: str,
        postponed_reason: Optional[str] = None,
    ) -> None:
        """Update English and Tamil rationales for a persisted roadmap item."""
        if postponed_reason is not None:
            self.execute(
                """
                UPDATE roadmap_items
                SET rationale_en = ?, rationale_ta = ?, postponed_reason = ?
                WHERE id = ?;
                """,
                (rationale_en.strip(), rationale_ta.strip(), postponed_reason.strip(), int(item_id)),
            )
        else:
            self.execute(
                """
                UPDATE roadmap_items
                SET rationale_en = ?, rationale_ta = ?
                WHERE id = ?;
                """,
                (rationale_en.strip(), rationale_ta.strip(), int(item_id)),
            )

    def update_roadmap_acceptance(
        self,
        roadmap_id: int,
        acceptance_status: str,
        status: Optional[str] = None,
        proposal_notes: Optional[str] = None,
    ) -> None:
        """Update human acceptance state ('proposed', 'accepted', 'rejected') for a roadmap."""
        if acceptance_status not in ("proposed", "accepted", "rejected"):
            raise ValueError(f"Invalid acceptance_status '{acceptance_status}'.")
        current = self.fetch_one("SELECT * FROM roadmaps WHERE id = ?;", (int(roadmap_id),))
        if current is None:
            raise ValueError(f"Roadmap id={roadmap_id} not found.")
        next_status = status or str(current["status"])
        next_notes = proposal_notes if proposal_notes is not None else str(current.get("proposal_notes") or "")
        self.execute(
            """
            UPDATE roadmaps
            SET acceptance_status = ?, status = ?, proposal_notes = ?
            WHERE id = ?;
            """,
            (acceptance_status, next_status, next_notes, int(roadmap_id)),
        )

    def get_roadmap(self, roadmap_id: int) -> Optional[Dict[str, Any]]:
        """Fetch a single roadmap record by primary key."""
        return self.fetch_one("SELECT * FROM roadmaps WHERE id = ?;", (int(roadmap_id),))

    def get_active_roadmap(
        self, student_id: int, domain_id: str
    ) -> Optional[Dict[str, Any]]:
        """Fetch the active accepted roadmap for a student and domain."""
        return self.fetch_one(
            """
            SELECT * FROM roadmaps
            WHERE student_id = ? AND domain_id = ? AND status = 'active'
              AND acceptance_status = 'accepted'
            ORDER BY version DESC, id DESC LIMIT 1;
            """,
            (int(student_id), domain_id.strip()),
        )

    def get_latest_proposed_roadmap(
        self, student_id: int, domain_id: str
    ) -> Optional[Dict[str, Any]]:
        """Fetch the newest pending proposed recovery roadmap awaiting human approval."""
        return self.fetch_one(
            """
            SELECT * FROM roadmaps
            WHERE student_id = ? AND domain_id = ? AND acceptance_status = 'proposed'
            ORDER BY version DESC, id DESC LIMIT 1;
            """,
            (int(student_id), domain_id.strip()),
        )

    def list_roadmap_items(self, roadmap_id: int) -> List[Dict[str, Any]]:
        """Fetch ordered roadmap items joined with course metadata."""
        return self.fetch_all(
            """
            SELECT
                ri.id AS item_id,
                ri.roadmap_id,
                ri.course_id,
                ri.sequence_order,
                ri.scheduled_week,
                ri.due_date,
                ri.rationale_en,
                ri.rationale_ta,
                ri.satisfies_prereqs_for_json,
                ri.postponed_reason,
                ri.is_locked_completed,
                c.title,
                c.domain_id,
                c.topic,
                c.difficulty,
                c.duration_hours,
                c.prerequisites_json,
                c.provider,
                c.source_url,
                c.learning_format,
                c.description
            FROM roadmap_items ri
            JOIN courses c ON c.course_id = ri.course_id
            WHERE ri.roadmap_id = ?
            ORDER BY ri.sequence_order ASC;
            """,
            (int(roadmap_id),),
        )

    # --- Module Progress Helpers (Phase 5 & Phase 6) ---

    def upsert_module_progress(
        self,
        student_id: int,
        course_id: str,
        roadmap_id: Optional[int],
        status: str,
        completion_percent: float,
        hours_spent: float = 0.0,
    ) -> None:
        """Insert or update a student's progress on a course module."""
        completed_at_expr = "datetime('now')" if status == "completed" else "NULL"
        self.execute(
            f"""
            INSERT INTO module_progress (
                student_id, course_id, roadmap_id, status,
                completion_percent, hours_spent, completed_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, {completed_at_expr}, datetime('now'))
            ON CONFLICT(student_id, course_id) DO UPDATE SET
                roadmap_id = COALESCE(excluded.roadmap_id, module_progress.roadmap_id),
                status = excluded.status,
                completion_percent = excluded.completion_percent,
                hours_spent = excluded.hours_spent,
                completed_at = CASE
                    WHEN excluded.status = 'completed'
                    THEN COALESCE(module_progress.completed_at, datetime('now'))
                    ELSE NULL
                END,
                updated_at = datetime('now');
            """,
            (
                int(student_id),
                course_id.strip(),
                int(roadmap_id) if roadmap_id is not None else None,
                status.strip(),
                round(float(completion_percent), 2),
                round(float(hours_spent), 2),
            ),
        )

    def get_student_progress(self, student_id: int) -> List[Dict[str, Any]]:
        """List all module progress rows for a student."""
        return self.fetch_all(
            """
            SELECT mp.*, c.title, c.domain_id, c.topic, c.duration_hours
            FROM module_progress mp
            JOIN courses c ON c.course_id = mp.course_id
            WHERE mp.student_id = ?
            ORDER BY mp.updated_at DESC, mp.id ASC;
            """,
            (int(student_id),),
        )

    def get_completed_course_ids(self, student_id: int) -> List[str]:
        """Return course_ids marked completed by the student."""
        rows = self.fetch_all(
            """
            SELECT course_id FROM module_progress
            WHERE student_id = ? AND status = 'completed'
            ORDER BY course_id ASC;
            """,
            (int(student_id),),
        )
        return [str(r["course_id"]) for r in rows]

    # --- Feedback & Replanning History Helpers (Phase 5 & Phase 6) ---

    def save_feedback(
        self,
        student_id: int,
        course_id: str,
        roadmap_id: Optional[int],
        difficulty_rating: int,
        pace_feedback: str,
        needs_help: bool,
        comments: str = "",
    ) -> int:
        """Persist student module feedback."""
        return self.execute(
            """
            INSERT INTO student_feedback (
                student_id, course_id, roadmap_id, difficulty_rating,
                pace_feedback, needs_help, comments
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                int(student_id),
                course_id.strip(),
                int(roadmap_id) if roadmap_id is not None else None,
                int(difficulty_rating),
                pace_feedback.strip(),
                1 if needs_help else 0,
                comments.strip(),
            ),
        )

    def list_student_feedback(self, student_id: int) -> List[Dict[str, Any]]:
        """List feedback submissions for a student ordered newest first."""
        return self.fetch_all(
            """
            SELECT sf.*, c.title AS course_title
            FROM student_feedback sf
            JOIN courses c ON c.course_id = sf.course_id
            WHERE sf.student_id = ?
            ORDER BY sf.submitted_at DESC, sf.id DESC;
            """,
            (int(student_id),),
        )

    def record_replanning_event(
        self,
        student_id: int,
        previous_roadmap_id: Optional[int],
        new_roadmap_id: int,
        trigger_reason: str,
        preserved_course_ids: Sequence[str],
        explanation_en: str = "",
        explanation_ta: str = "",
    ) -> int:
        """Persist a dynamic replanning audit entry."""
        return self.execute(
            """
            INSERT INTO replanning_history (
                student_id, previous_roadmap_id, new_roadmap_id,
                trigger_reason, preserved_course_ids_json,
                explanation_en, explanation_ta
            )
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                int(student_id),
                int(previous_roadmap_id) if previous_roadmap_id is not None else None,
                int(new_roadmap_id),
                trigger_reason.strip(),
                json.dumps(list(preserved_course_ids)),
                explanation_en.strip(),
                explanation_ta.strip(),
            ),
        )

    def list_replanning_history(self, student_id: int) -> List[Dict[str, Any]]:
        """List dynamic roadmap replanning events for a student newest first."""
        return self.fetch_all(
            """
            SELECT * FROM replanning_history
            WHERE student_id = ?
            ORDER BY created_at DESC, id DESC;
            """,
            (int(student_id),),
        )

    # --- Learner Authentication & Agent Execution Logging Helpers (Phase 2) ---

    def set_student_password_hash(self, student_id: int, password_hash: str) -> None:
        """Persist a salted password hash for learner authentication."""
        self.execute(
            """
            UPDATE students
            SET password_hash = ?, updated_at = datetime('now')
            WHERE id = ?;
            """,
            (password_hash.strip(), int(student_id)),
        )

    def record_student_login(self, student_id: int) -> None:
        """Update last_login_at timestamp for an authenticated student."""
        self.execute(
            """
            UPDATE students
            SET last_login_at = datetime('now')
            WHERE id = ?;
            """,
            (int(student_id),),
        )

    def update_student_streak(
        self, student_id: int, streak_days: int, last_study_date: str
    ) -> None:
        """Update learner non-punitive study streak counters."""
        self.execute(
            """
            UPDATE students
            SET study_streak_days = ?, last_study_date = ?, updated_at = datetime('now')
            WHERE id = ?;
            """,
            (int(streak_days), last_study_date.strip(), int(student_id)),
        )

    def log_agent_execution(
        self,
        student_id: Optional[int],
        agent_name: str,
        workflow_state: str,
        execution_mode: str,
        request_fingerprint: str,
        status: str,
        retry_count: int = 0,
        duration_ms: float = 0.0,
        error_message: str = "",
    ) -> int:
        """Record an agent or Orchestrate execution entry for audit and deduplication."""
        return self.execute(
            """
            INSERT INTO agent_execution_logs (
                student_id, agent_name, workflow_state, execution_mode,
                request_fingerprint, status, retry_count, duration_ms, error_message
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                int(student_id) if student_id is not None else None,
                agent_name.strip(),
                workflow_state.strip(),
                execution_mode.strip(),
                request_fingerprint.strip(),
                status.strip(),
                int(retry_count),
                round(float(duration_ms), 2),
                error_message.strip(),
            ),
        )

    def find_recent_successful_execution(
        self,
        student_id: Optional[int],
        agent_name: str,
        request_fingerprint: str,
        within_seconds: int = 10,
    ) -> Optional[Dict[str, Any]]:
        """Check whether an identical agent execution succeeded within the deduplication window."""
        if not request_fingerprint.strip():
            return None
        if student_id is None:
            return self.fetch_one(
                """
                SELECT * FROM agent_execution_logs
                WHERE student_id IS NULL
                  AND agent_name = ?
                  AND request_fingerprint = ?
                  AND status = 'succeeded'
                  AND created_at >= datetime('now', ?)
                ORDER BY id DESC LIMIT 1;
                """,
                (agent_name.strip(), request_fingerprint.strip(), f"-{int(within_seconds)} seconds"),
            )
        return self.fetch_one(
            """
            SELECT * FROM agent_execution_logs
            WHERE student_id = ?
              AND agent_name = ?
              AND request_fingerprint = ?
              AND status = 'succeeded'
              AND created_at >= datetime('now', ?)
            ORDER BY id DESC LIMIT 1;
            """,
            (
                int(student_id),
                agent_name.strip(),
                request_fingerprint.strip(),
                f"-{int(within_seconds)} seconds",
            ),
        )

    def list_agent_executions(
        self, student_id: Optional[int] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Fetch recent agent execution logs scoped by student when provided."""
        if student_id is not None:
            return self.fetch_all(
                """
                SELECT * FROM agent_execution_logs
                WHERE student_id = ?
                ORDER BY id DESC LIMIT ?;
                """,
                (int(student_id), int(limit)),
            )
        return self.fetch_all(
            """
            SELECT * FROM agent_execution_logs
            ORDER BY id DESC LIMIT ?;
            """,
            (int(limit),),
        )

    # --- Career Requirements Helpers (Phase 3) ---

    def upsert_career_requirement(
        self,
        role_id: str,
        role_title: str,
        domain_id: str,
        topic: str,
        required_level: str,
        minimum_score: float,
        importance_weight: float = 1.0,
        description: str = "",
    ) -> None:
        """Insert or update a target career topic requirement row."""
        self.execute(
            """
            INSERT INTO career_requirements (
                role_id, role_title, domain_id, topic,
                required_level, minimum_score, importance_weight, description
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(role_id, topic) DO UPDATE SET
                role_title = excluded.role_title,
                domain_id = excluded.domain_id,
                required_level = excluded.required_level,
                minimum_score = excluded.minimum_score,
                importance_weight = excluded.importance_weight,
                description = excluded.description;
            """,
            (
                role_id.strip(),
                role_title.strip(),
                domain_id.strip(),
                topic.strip(),
                required_level.strip().lower(),
                round(float(minimum_score), 2),
                round(float(importance_weight), 2),
                description.strip(),
            ),
        )

    def list_career_requirements(
        self, role_id: Optional[str] = None, domain_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """List career requirements optionally filtered by role_id or domain_id."""
        if role_id:
            return self.fetch_all(
                "SELECT * FROM career_requirements WHERE role_id = ? ORDER BY importance_weight DESC, topic ASC;",
                (role_id.strip(),),
            )
        if domain_id:
            return self.fetch_all(
                "SELECT * FROM career_requirements WHERE domain_id = ? ORDER BY role_id ASC, topic ASC;",
                (domain_id.strip(),),
            )
        return self.fetch_all("SELECT * FROM career_requirements ORDER BY role_id ASC, topic ASC;")

    # --- Knowledge Retention & Revision Helpers (Phase 4) ---

    def create_revision_item(
        self,
        student_id: int,
        domain_id: str,
        topic: str,
        interval_stage: int,
        due_date: str,
        pre_revision_score: float,
    ) -> int:
        """Schedule a spaced-repetition revision task."""
        return self.execute(
            """
            INSERT INTO revision_schedule (
                student_id, domain_id, topic, interval_stage,
                due_date, status, pre_revision_score
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?);
            """,
            (
                int(student_id),
                domain_id.strip(),
                topic.strip(),
                int(interval_stage),
                due_date.strip(),
                round(float(pre_revision_score), 2),
            ),
        )

    def complete_revision_item(
        self, revision_id: int, post_revision_score: float, status: str = "completed"
    ) -> None:
        """Record completion of a revision mini-assessment."""
        self.execute(
            """
            UPDATE revision_schedule
            SET status = ?,
                post_revision_score = ?,
                completed_at = datetime('now')
            WHERE id = ?;
            """,
            (status.strip(), round(float(post_revision_score), 2), int(revision_id)),
        )

    def list_revision_schedule(
        self,
        student_id: int,
        domain_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch spaced-repetition schedule entries for a student."""
        clauses = ["student_id = ?"]
        params: List[Any] = [int(student_id)]
        if domain_id:
            clauses.append("domain_id = ?")
            params.append(domain_id.strip())
        if status:
            clauses.append("status = ?")
            params.append(status.strip())
        where_sql = " AND ".join(clauses)
        return self.fetch_all(
            f"SELECT * FROM revision_schedule WHERE {where_sql} ORDER BY due_date ASC, id ASC;",
            params,
        )

    # --- Project-Based Learning Helpers (Phase 4) ---

    def upsert_learning_project(
        self,
        project_id: str,
        title: str,
        domain_id: str,
        complexity_level: str,
        target_skills: Sequence[str],
        prerequisite_courses: Sequence[str],
        estimated_hours: float,
        objectives: Sequence[str],
        expected_outcomes: Sequence[str],
        description: str = "",
    ) -> None:
        """Insert or update a catalog mini-project."""
        self.execute(
            """
            INSERT INTO learning_projects (
                project_id, title, domain_id, complexity_level,
                target_skills_json, prerequisite_courses_json, estimated_hours,
                objectives_json, expected_outcomes_json, description
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_id) DO UPDATE SET
                title = excluded.title,
                domain_id = excluded.domain_id,
                complexity_level = excluded.complexity_level,
                target_skills_json = excluded.target_skills_json,
                prerequisite_courses_json = excluded.prerequisite_courses_json,
                estimated_hours = excluded.estimated_hours,
                objectives_json = excluded.objectives_json,
                expected_outcomes_json = excluded.expected_outcomes_json,
                description = excluded.description;
            """,
            (
                project_id.strip(),
                title.strip(),
                domain_id.strip(),
                complexity_level.strip().lower(),
                json.dumps(list(target_skills)),
                json.dumps(list(prerequisite_courses)),
                round(float(estimated_hours), 2),
                json.dumps(list(objectives)),
                json.dumps(list(expected_outcomes)),
                description.strip(),
            ),
        )

    def list_learning_projects(self, domain_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """List catalog mini-projects optionally filtered by domain_id."""
        if domain_id:
            return self.fetch_all(
                "SELECT * FROM learning_projects WHERE domain_id = ? ORDER BY project_id ASC;",
                (domain_id.strip(),),
            )
        return self.fetch_all("SELECT * FROM learning_projects ORDER BY domain_id ASC, project_id ASC;")

    def upsert_project_progress(
        self,
        student_id: int,
        project_id: str,
        status: str,
        submission_notes: str = "",
    ) -> None:
        """Insert or update a learner's mini-project status and notes."""
        completed_expr = "datetime('now')" if status == "completed" else "NULL"
        self.execute(
            f"""
            INSERT INTO project_progress (
                student_id, project_id, status, submission_notes, completed_at, updated_at
            )
            VALUES (?, ?, ?, ?, {completed_expr}, datetime('now'))
            ON CONFLICT(student_id, project_id) DO UPDATE SET
                status = excluded.status,
                submission_notes = excluded.submission_notes,
                completed_at = CASE
                    WHEN excluded.status = 'completed'
                    THEN COALESCE(project_progress.completed_at, datetime('now'))
                    ELSE NULL
                END,
                updated_at = datetime('now');
            """,
            (int(student_id), project_id.strip(), status.strip(), submission_notes.strip()),
        )

    def list_project_progress(self, student_id: int) -> List[Dict[str, Any]]:
        """List mini-project progress rows for a student."""
        return self.fetch_all(
            """
            SELECT pp.*, lp.title, lp.domain_id, lp.complexity_level, lp.estimated_hours
            FROM project_progress pp
            JOIN learning_projects lp ON lp.project_id = pp.project_id
            WHERE pp.student_id = ?
            ORDER BY pp.updated_at DESC, pp.id ASC;
            """,
            (int(student_id),),
        )

    # --- Recommendation Feedback & Motivation Milestones (Phase 5) ---

    def save_recommendation_feedback(
        self,
        student_id: int,
        course_id: str,
        rating: str,
        roadmap_id: Optional[int] = None,
        comment: str = "",
    ) -> int:
        """Persist human rating on why a course was recommended."""
        return self.execute(
            """
            INSERT INTO recommendation_feedback (
                student_id, course_id, roadmap_id, rating, comment
            )
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                int(student_id),
                course_id.strip(),
                int(roadmap_id) if roadmap_id is not None else None,
                rating.strip(),
                comment.strip(),
            ),
        )

    def list_recommendation_feedback(self, student_id: int) -> List[Dict[str, Any]]:
        """List learner ratings on course recommendations newest first."""
        return self.fetch_all(
            """
            SELECT rf.*, c.title AS course_title
            FROM recommendation_feedback rf
            JOIN courses c ON c.course_id = rf.course_id
            WHERE rf.student_id = ?
            ORDER BY rf.created_at DESC, rf.id DESC;
            """,
            (int(student_id),),
        )

    def award_milestone(
        self,
        student_id: int,
        milestone_key: str,
        badge_title: str,
        description: str = "",
    ) -> bool:
        """Award an achievement milestone once (idempotent). Returns True if newly earned."""
        existing = self.fetch_one(
            "SELECT id FROM learning_milestones WHERE student_id = ? AND milestone_key = ?;",
            (int(student_id), milestone_key.strip()),
        )
        if existing is not None:
            return False
        self.execute(
            """
            INSERT INTO learning_milestones (
                student_id, milestone_key, badge_title, description
            )
            VALUES (?, ?, ?, ?);
            """,
            (int(student_id), milestone_key.strip(), badge_title.strip(), description.strip()),
        )
        return True

    def list_milestones(self, student_id: int) -> List[Dict[str, Any]]:
        """List earned learning motivation milestones newest first."""
        return self.fetch_all(
            """
            SELECT * FROM learning_milestones
            WHERE student_id = ?
            ORDER BY earned_at DESC, id DESC;
            """,
            (int(student_id),),
        )



