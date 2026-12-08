"""Shared Streamlit UI context, database initialization, and learner session isolation."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from agents.intake_agent import (
    VALID_EXPERIENCE_LEVELS,
    VALID_LANGUAGES,
    VALID_LEARNING_PREFERENCES,
    IntakeAgent,
    IntakeValidationError,
    StudentProfile,
)
from agents.project_agent import ProjectAgent
from agents.skill_gap_agent import SkillGapAgent
from core.auth import (
    AuthService,
    AuthenticationError,
    LegacyAccountActivationRequired,
)
from core.catalog_loader import sync_catalog_to_db
from core.config import load_config
from core.domains import list_domains
from database.db_manager import DatabaseError, DatabaseManager


AUTH_SESSION_KEY = "auth_student_id"


@st.cache_resource
def get_db_manager() -> DatabaseManager:
    """Initialize SQLite schema, run non-destructive migrations, and sync catalog datasets once."""
    config = load_config()
    db = DatabaseManager(db_path=config.db_path, schema_path=config.schema_path)
    db.init_db()
    sync_catalog_to_db(db)
    SkillGapAgent(db)
    ProjectAgent(db)
    return db


def get_authenticated_student(db: DatabaseManager) -> Optional[StudentProfile]:
    """Return the currently authenticated learner profile, or None if signed out."""
    student_id = st.session_state.get(AUTH_SESSION_KEY)
    if student_id is None:
        return None
    profile = IntakeAgent(db).get_student(int(student_id))
    if profile is None:
        st.session_state.pop(AUTH_SESSION_KEY, None)
        return None
    return profile


def render_sidebar_session(db: DatabaseManager) -> Optional[StudentProfile]:
    """Render authenticated learner status and Sign Out button in the sidebar."""
    student = get_authenticated_student(db)
    with st.sidebar:
        st.title("LearnMate")
        st.caption("Agentic AI for Personalized Course Pathways")
        st.divider()
        if student is not None:
            st.markdown(f"**Signed in:** {student.full_name}")
            st.caption(student.email)
            if st.button("Sign Out", use_container_width=True, key="sidebar_sign_out"):
                st.session_state.pop(AUTH_SESSION_KEY, None)
                st.rerun()
        else:
            st.info("Sign in or register to access your personalized learning workspace.")
    return student


def render_auth_gate(db: DatabaseManager) -> Optional[StudentProfile]:
    """Render sign-in, legacy account activation, and new learner registration."""
    auth_service = AuthService(db)
    domains = list_domains(active_only=True)
    domain_map = {d.display_name: d.domain_id for d in domains}

    st.subheader("Learner Sign In or Registration")
    st.caption(
        "Your assessments, roadmaps, and analytics are isolated to your authenticated learner account."
    )

    tab_login, tab_register, tab_activate = st.tabs(
        ["Sign In", "Create Learner Account", "Activate Existing Profile"]
    )

    with tab_login:
        with st.form("learnmate_login_form"):
            login_email = st.text_input("Email Address", placeholder="learner@example.com")
            login_password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign In", type="primary")

        if submitted:
            try:
                profile = auth_service.authenticate(login_email, login_password)
                st.session_state[AUTH_SESSION_KEY] = profile.id
                st.success(f"Welcome back, {profile.full_name}.")
                st.rerun()
            except LegacyAccountActivationRequired as exc:
                st.warning(str(exc))
            except AuthenticationError as exc:
                st.error(str(exc))

    with tab_register:
        with st.form("learnmate_register_form"):
            c1, c2 = st.columns(2)
            with c1:
                full_name = st.text_input("Full Name *", placeholder="e.g., Kavya Natarajan")
                email = st.text_input("Email Address *", placeholder="e.g., kavya@example.com")
                password = st.text_input("Password (min 6 characters) *", type="password")
                selected_domains = st.multiselect(
                    "Domains of Interest *",
                    options=list(domain_map.keys()),
                    default=[domains[0].display_name] if domains else [],
                )
            with c2:
                career_goal = st.text_input(
                    "Target Career Goal *",
                    placeholder="e.g., Frontend Developer",
                )
                experience_level = st.selectbox(
                    "Experience Level",
                    options=list(VALID_EXPERIENCE_LEVELS),
                    format_func=lambda v: v.capitalize(),
                )
                weekly_hours = st.slider("Weekly Study Hours", 1.0, 40.0, 6.0, 0.5)
                learning_preference = st.selectbox(
                    "Learning Preference",
                    options=list(VALID_LEARNING_PREFERENCES),
                )
                preferred_language = st.selectbox(
                    "Preferred Language",
                    options=list(VALID_LANGUAGES),
                    format_func=lambda v: "English (en)" if v == "en" else "Tamil (ta)",
                )
            reg_submitted = st.form_submit_button("Create Account", type="primary")

        if reg_submitted:
            try:
                profile = auth_service.register_learner(
                    full_name=full_name,
                    email=email,
                    password=password,
                    interests=[domain_map[d] for d in selected_domains],
                    career_goal=career_goal,
                    experience_level=experience_level,
                    weekly_study_hours=weekly_hours,
                    learning_preference=learning_preference,
                    preferred_language=preferred_language,
                )
                st.session_state[AUTH_SESSION_KEY] = profile.id
                st.success(f"Account created for {profile.full_name}.")
                st.rerun()
            except (AuthenticationError, IntakeValidationError, DatabaseError) as exc:
                st.error(str(exc))

    with tab_activate:
        st.caption(
            "If you created a student profile before Phase 2 authentication was enabled, "
            "set a password here to unlock your existing records."
        )
        with st.form("learnmate_activate_form"):
            act_email = st.text_input("Existing Profile Email")
            act_password = st.text_input("New Password (min 6 characters)", type="password")
            act_submitted = st.form_submit_button("Set Password and Sign In")

        if act_submitted:
            try:
                profile = auth_service.activate_legacy_account(act_email, act_password)
                st.session_state[AUTH_SESSION_KEY] = profile.id
                st.success(f"Password activated for {profile.full_name}.")
                st.rerun()
            except AuthenticationError as exc:
                st.error(str(exc))

    return None


def require_authenticated_student(db: DatabaseManager) -> Optional[StudentProfile]:
    """Ensure a learner is authenticated; render auth gate and return None otherwise."""
    student = render_sidebar_session(db)
    if student is not None:
        return student
    render_auth_gate(db)
    return None
