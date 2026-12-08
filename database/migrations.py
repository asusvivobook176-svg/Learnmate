"""Non-destructive SQLite schema migrations for LearnMate.

Safely upgrades existing databases without deleting learner data by inspecting
PRAGMA table_info before issuing ALTER TABLE statements.
"""

from __future__ import annotations

import sqlite3
from typing import Dict, List, Set, Tuple

from core.logger import get_logger


logger = get_logger(__name__)

# (table_name, column_name, column_definition_sql)
COLUMN_MIGRATIONS: Tuple[Tuple[str, str, str], ...] = (
    ("students", "password_hash", "TEXT NOT NULL DEFAULT ''"),
    ("students", "study_streak_days", "INTEGER NOT NULL DEFAULT 0"),
    ("students", "last_study_date", "TEXT"),
    ("students", "last_login_at", "TEXT"),
    ("student_skills", "manual_override_level", "TEXT"),
    ("student_skills", "override_reason", "TEXT NOT NULL DEFAULT ''"),
    ("student_skills", "confidence_score", "REAL NOT NULL DEFAULT 0.0"),
    ("roadmaps", "target_completion_date", "TEXT"),
    ("roadmaps", "acceptance_status", "TEXT NOT NULL DEFAULT 'accepted'"),
    ("roadmaps", "proposal_notes", "TEXT NOT NULL DEFAULT ''"),
    ("roadmap_items", "due_date", "TEXT"),
    ("roadmap_items", "satisfies_prereqs_for_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("roadmap_items", "postponed_reason", "TEXT NOT NULL DEFAULT ''"),
)


def _get_existing_columns(conn: sqlite3.Connection, table_name: str) -> Set[str]:
    rows = conn.execute(f'PRAGMA table_info("{table_name}");').fetchall()
    return {str(row[1]) for row in rows}


def run_migrations(conn: sqlite3.Connection) -> List[str]:
    """Apply missing column migrations idempotently and return applied changes."""
    applied: List[str] = []
    cached_columns: Dict[str, Set[str]] = {}

    for table_name, col_name, col_def in COLUMN_MIGRATIONS:
        if table_name not in cached_columns:
            cached_columns[table_name] = _get_existing_columns(conn, table_name)

        if not cached_columns[table_name]:
            # Table does not exist yet; schema.sql will create it with all columns.
            continue

        if col_name not in cached_columns[table_name]:
            conn.execute(
                f'ALTER TABLE "{table_name}" ADD COLUMN "{col_name}" {col_def};'
            )
            cached_columns[table_name].add(col_name)
            applied.append(f"{table_name}.{col_name}")
            logger.info("Applied non-destructive migration: %s.%s", table_name, col_name)

    return applied
