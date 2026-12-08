"""Learner authentication and data isolation service for LearnMate."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Sequence

from agents.intake_agent import IntakeAgent, StudentProfile
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

PBKDF2_ITERATIONS = 120_000
MIN_PASSWORD_LENGTH = 6


class AuthenticationError(Exception):
    """Raised when learner sign-in or registration fails."""


class LegacyAccountActivationRequired(AuthenticationError):
    """Raised when a pre-auth student profile needs an initial password set."""


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthenticationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 salt$digest string."""
    if not stored_hash or "$" not in stored_hash:
        return False
    salt, expected_digest = stored_hash.split("$", 1)
    candidate = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return hmac.compare_digest(candidate, expected_digest)


def assert_student_access(authenticated_student_id: int, target_student_id: int) -> None:
    """Enforce strict learner data isolation across services and UI actions."""
    if int(authenticated_student_id) != int(target_student_id):
        raise PermissionError("Access denied: learners may only access their own records.")


class AuthService:
    """Handles learner registration, login, and password activation."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.intake_agent = IntakeAgent(db)

    def register_learner(
        self,
        full_name: str,
        email: str,
        password: str,
        interests: Sequence[str],
        career_goal: str,
        experience_level: str = "beginner",
        weekly_study_hours: float = 6.0,
        learning_preference: str = "balanced",
        preferred_language: str = "en",
    ) -> StudentProfile:
        """Register a new authenticated learner profile with a salted password hash."""
        clean_email = email.strip().lower()
        if self.db.get_student_by_email(clean_email) is not None:
            raise AuthenticationError(
                "An account with this email already exists. Please sign in instead."
            )

        pw_hash = hash_password(password)
        profile = self.intake_agent.register_or_update_student(
            full_name=full_name,
            email=clean_email,
            interests=interests,
            career_goal=career_goal,
            experience_level=experience_level,
            weekly_study_hours=weekly_study_hours,
            learning_preference=learning_preference,
            preferred_language=preferred_language,
        )
        self.db.set_student_password_hash(profile.id, pw_hash)
        self.db.record_student_login(profile.id)
        logger.info("Registered authenticated learner id=%d email=%s", profile.id, clean_email)
        refreshed = self.intake_agent.get_student(profile.id)
        if refreshed is None:
            raise RuntimeError("Failed to load registered learner profile.")
        return refreshed

    def authenticate(self, email: str, password: str) -> StudentProfile:
        """Verify email and password and return the authenticated learner profile."""
        clean_email = email.strip().lower()
        row = self.db.get_student_by_email(clean_email)
        if row is None:
            raise AuthenticationError("Invalid email or password.")

        stored_hash = str(row.get("password_hash") or "").strip()
        if not stored_hash:
            raise LegacyAccountActivationRequired(
                "This existing profile does not have a password yet. Set a password below to activate sign-in."
            )

        if not verify_password(password, stored_hash):
            raise AuthenticationError("Invalid email or password.")

        student_id = int(row["id"])
        self.db.record_student_login(student_id)
        profile = self.intake_agent.get_student(student_id)
        if profile is None:
            raise AuthenticationError("Student profile could not be loaded.")
        logger.info("Authenticated learner id=%d email=%s", student_id, clean_email)
        return profile

    def activate_legacy_account(self, email: str, new_password: str) -> StudentProfile:
        """Set an initial password for a pre-Phase-2 learner record without losing data."""
        clean_email = email.strip().lower()
        row = self.db.get_student_by_email(clean_email)
        if row is None:
            raise AuthenticationError("No existing profile matches that email.")

        if str(row.get("password_hash") or "").strip():
            raise AuthenticationError("This account already has a password configured.")

        pw_hash = hash_password(new_password)
        student_id = int(row["id"])
        self.db.set_student_password_hash(student_id, pw_hash)
        self.db.record_student_login(student_id)
        profile = self.intake_agent.get_student(student_id)
        if profile is None:
            raise AuthenticationError("Student profile could not be loaded.")
        logger.info("Activated password for legacy learner id=%d", student_id)
        return profile
