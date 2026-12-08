"""Streamlit page: My Learning Profile (Intake Agent, Authentication, and Domain Explorer)."""

from __future__ import annotations

import streamlit as st

from agents.intake_agent import (
    VALID_EXPERIENCE_LEVELS,
    VALID_LANGUAGES,
    VALID_LEARNING_PREFERENCES,
    IntakeAgent,
    IntakeValidationError,
)
from core.domains import list_domains
from core.motivation import MotivationService
from core.ui_context import get_db_manager, require_authenticated_student
from database.db_manager import DatabaseError


st.set_page_config(
    page_title="My Learning Profile | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("My Learning Profile")
    st.write(
        "Manage your career goal, weekly study availability, learning format, and language preference."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    intake_agent = IntakeAgent(db)
    domains = list_domains(active_only=True)
    domain_by_name = {d.display_name: d.domain_id for d in domains}
    id_to_name = {d.domain_id: d.display_name for d in domains}

    default_domain_names = [
        id_to_name[d_id] for d_id in student.interests if d_id in id_to_name
    ] or ([domains[0].display_name] if domains else [])

    with st.form("student_intake_form"):
        col_left, col_right = st.columns(2)

        with col_left:
            full_name = st.text_input("Full Name *", value=student.full_name)
            st.text_input("Authenticated Email", value=student.email, disabled=True)
            selected_domain_names = st.multiselect(
                "Domains of Interest *",
                options=list(domain_by_name.keys()),
                default=default_domain_names,
            )
            career_goal = st.text_input("Target Career Goal *", value=student.career_goal)

        with col_right:
            exp_idx = (
                VALID_EXPERIENCE_LEVELS.index(student.experience_level)
                if student.experience_level in VALID_EXPERIENCE_LEVELS
                else 0
            )
            experience_level = st.selectbox(
                "Current Experience Level",
                options=list(VALID_EXPERIENCE_LEVELS),
                index=exp_idx,
                format_func=lambda v: v.capitalize(),
            )
            weekly_hours = st.slider(
                "Weekly Study Hours Available",
                min_value=1.0,
                max_value=40.0,
                value=float(student.weekly_study_hours),
                step=0.5,
            )
            pref_idx = (
                VALID_LEARNING_PREFERENCES.index(student.learning_preference)
                if student.learning_preference in VALID_LEARNING_PREFERENCES
                else 3
            )
            learning_preference = st.selectbox(
                "Learning Format Preference",
                options=list(VALID_LEARNING_PREFERENCES),
                index=pref_idx,
                format_func=lambda v: v.replace("_", " ").title(),
            )
            lang_idx = (
                VALID_LANGUAGES.index(student.preferred_language)
                if student.preferred_language in VALID_LANGUAGES
                else 0
            )
            preferred_language = st.selectbox(
                "Preferred Explanation Language",
                options=list(VALID_LANGUAGES),
                index=lang_idx,
                format_func=lambda v: "English (en)" if v == "en" else "Tamil / தமிழ் (ta)",
            )

        submitted = st.form_submit_button("Save Learning Profile", type="primary")

    if submitted:
        try:
            selected_domain_ids = [domain_by_name[name] for name in selected_domain_names]
            updated = intake_agent.register_or_update_student(
                full_name=full_name,
                email=student.email,
                interests=selected_domain_ids,
                career_goal=career_goal,
                experience_level=experience_level,
                weekly_study_hours=weekly_hours,
                learning_preference=learning_preference,
                preferred_language=preferred_language,
            )
            MotivationService(db).evaluate_and_award_milestones(updated.id)
            st.success(f"Saved profile for {updated.full_name}.")
            st.rerun()
        except (IntakeValidationError, DatabaseError) as exc:
            st.error(str(exc))

    st.divider()
    st.subheader("Registered Learning Domains")
    for domain in domains:
        with st.expander(f"{domain.display_name} ({domain.domain_id})"):
            st.write(domain.description)
            st.markdown(f"**Target Roles:** {', '.join(domain.target_roles)}")
            st.markdown("**Core Skill Areas:**")
            for topic in domain.core_topics:
                st.markdown(f"- {topic}")


if __name__ == "__main__":
    main()
