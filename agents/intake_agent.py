"""Intake Agent for collecting and persisting student profiles and preferences."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

VALID_EXPERIENCE_LEVELS = ("beginner", "intermediate", "advanced")
VALID_LEARNING_PREFERENCES = ("hands_on", "video", "reading", "balanced")
VALID_LANGUAGES = ("en", "ta")


@dataclass(frozen=True)
class StudentProfile:
    """Structured student profile returned by IntakeAgent."""

    id: int
    full_name: str
    email: str
    interests: tuple[str, ...]
    career_goal: str
    experience_level: str
    weekly_study_hours: float
    learning_preference: str
    preferred_language: str
    created_at: str
    updated_at: str
    study_streak_days: int = 0
    last_study_date: Optional[str] = None


class IntakeValidationError(ValueError):
    """Raised when student intake inputs fail validation."""


def _row_to_profile(row: Dict[str, Any]) -> StudentProfile:
    raw_interests = row.get("interests_json") or "[]"
    try:
        parsed_interests = tuple(json.loads(raw_interests))
    except (TypeError, json.JSONDecodeError):
        parsed_interests = ()

    return StudentProfile(
        id=int(row["id"]),
        full_name=str(row["full_name"]),
        email=str(row["email"]),
        interests=parsed_interests,
        career_goal=str(row.get("career_goal") or ""),
        experience_level=str(row.get("experience_level") or "beginner"),
        weekly_study_hours=float(row.get("weekly_study_hours") or 6.0),
        learning_preference=str(row.get("learning_preference") or "balanced"),
        preferred_language=str(row.get("preferred_language") or "en"),
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
        study_streak_days=int(row.get("study_streak_days") or 0),
        last_study_date=str(row["last_study_date"]) if row.get("last_study_date") else None,
    )


class IntakeAgent:
    """Collects, validates, and persists student onboarding and preferences."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def validate_intake(
        self,
        full_name: str,
        email: str,
        interests: Sequence[str],
        career_goal: str,
        experience_level: str,
        weekly_study_hours: float,
        learning_preference: str,
        preferred_language: str,
    ) -> None:
        """Validate all intake fields before saving to SQLite."""
        if not full_name.strip():
            raise IntakeValidationError("Full name is required.")

        clean_email = email.strip().lower()
        if not clean_email or "@" not in clean_email or "." not in clean_email.split("@")[-1]:
            raise IntakeValidationError("Please enter a valid email address.")

        if not interests:
            raise IntakeValidationError("Select at least one learning domain of interest.")

        for domain_id in interests:
            domain = get_domain(domain_id)
            if domain is None or not domain.is_active:
                raise IntakeValidationError(f"Unsupported learning domain: '{domain_id}'.")

        if not career_goal.strip():
            raise IntakeValidationError("Please specify a target career goal.")

        if experience_level not in VALID_EXPERIENCE_LEVELS:
            raise IntakeValidationError(f"Invalid experience level: '{experience_level}'.")

        if not (1.0 <= float(weekly_study_hours) <= 80.0):
            raise IntakeValidationError("Weekly study hours must be between 1 and 80.")

        if learning_preference not in VALID_LEARNING_PREFERENCES:
            raise IntakeValidationError(f"Invalid learning preference: '{learning_preference}'.")

        if preferred_language not in VALID_LANGUAGES:
            raise IntakeValidationError(f"Unsupported language code: '{preferred_language}'.")

    def register_or_update_student(
        self,
        full_name: str,
        email: str,
        interests: Sequence[str],
        career_goal: str,
        experience_level: str = "beginner",
        weekly_study_hours: float = 6.0,
        learning_preference: str = "balanced",
        preferred_language: str = "en",
    ) -> StudentProfile:
        """Create a new student profile or update the existing profile matching email."""
        self.validate_intake(
            full_name=full_name,
            email=email,
            interests=interests,
            career_goal=career_goal,
            experience_level=experience_level,
            weekly_study_hours=weekly_study_hours,
            learning_preference=learning_preference,
            preferred_language=preferred_language,
        )

        clean_email = email.strip().lower()
        existing = self.db.get_student_by_email(clean_email)
        unique_interests = list(dict.fromkeys(interests))

        if existing is None:
            student_id = self.db.create_student(
                full_name=full_name,
                email=clean_email,
                interests=unique_interests,
                career_goal=career_goal,
                experience_level=experience_level,
                weekly_study_hours=weekly_study_hours,
                learning_preference=learning_preference,
                preferred_language=preferred_language,
            )
            logger.info("Created new student profile id=%d email=%s", student_id, clean_email)
        else:
            student_id = int(existing["id"])
            self.db.update_student(
                student_id=student_id,
                full_name=full_name,
                interests=unique_interests,
                career_goal=career_goal,
                experience_level=experience_level,
                weekly_study_hours=weekly_study_hours,
                learning_preference=learning_preference,
                preferred_language=preferred_language,
            )
            logger.info("Updated existing student profile id=%d email=%s", student_id, clean_email)

        saved = self.db.get_student_by_id(student_id)
        if saved is None:
            raise RuntimeError(f"Failed to retrieve saved student profile id={student_id}.")
        return _row_to_profile(saved)

    def get_student(self, student_id: int) -> Optional[StudentProfile]:
        """Fetch a single student profile by ID."""
        row = self.db.get_student_by_id(student_id)
        return _row_to_profile(row) if row is not None else None

    def list_students(self) -> List[StudentProfile]:
        """Return all stored student profiles."""
        return [_row_to_profile(row) for row in self.db.list_students()]
