"""Streamlit page: Project Recommendations (Progressive Skill-Mapped Mini-Projects)."""

from __future__ import annotations

import streamlit as st

from agents.project_agent import VALID_PROJECT_STATUSES, ProjectAgent
from core.domains import get_domain, list_domains
from core.motivation import MotivationService
from core.ui_context import get_db_manager, require_authenticated_student


st.set_page_config(
    page_title="Project Recommendations | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Project-Based Learning Recommendations")
    st.write(
        "Build practical portfolio projects mapped directly to your target skills. "
        "Projects progress gradually from starter exercises to intermediate apps and capstones."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    project_agent = ProjectAgent(db)
    motivation = MotivationService(db)

    available_domains = [
        get_domain(d_id) for d_id in student.interests if get_domain(d_id) is not None
    ] or list_domains(active_only=True)
    domain_options = {d.display_name: d.domain_id for d in available_domains if d is not None}

    selected_domain_name = st.selectbox("Select Domain", options=list(domain_options.keys()))
    domain_id = domain_options[selected_domain_name]

    projects = project_agent.recommend_projects(student_id=student.id, domain_id=domain_id)
    completed_count = sum(1 for p in projects if p.status == "completed")
    unlocked_count = sum(1 for p in projects if p.is_unlocked)

    m1, m2, m3 = st.columns(3)
    m1.metric("Domain Projects", len(projects))
    m2.metric("Unlocked Now", unlocked_count)
    m3.metric("Completed Projects", completed_count)

    for proj in projects:
        with st.container(border=True):
            header_l, header_r = st.columns([4, 1])
            with header_l:
                st.markdown(
                    f"**{proj.project_id}: {proj.title}**  "
                    f"({proj.complexity_level.capitalize()} | ~{proj.estimated_hours:.0f}h)"
                )
                st.caption(
                    f"Target Skills: {', '.join(proj.target_skills)}  |  "
                    f"Prerequisites: {', '.join(proj.prerequisite_courses) if proj.prerequisite_courses else 'None'}"
                )
            with header_r:
                badge_label = (
                    "Completed"
                    if proj.status == "completed"
                    else ("Unlocked" if proj.is_unlocked else "Locked")
                )
                st.markdown(f"**Status:** {badge_label}")

            st.write(proj.description)
            st.caption(proj.relevance_reason)

            c_obj, c_out = st.columns(2)
            with c_obj:
                st.markdown("**Objectives:**")
                for obj in proj.objectives:
                    st.markdown(f"- {obj}")
            with c_out:
                st.markdown("**Expected Outcomes:**")
                for out in proj.expected_outcomes:
                    st.markdown(f"- {out}")

            with st.form(key=f"proj_form_{proj.project_id}"):
                f1, f2, f3 = st.columns([2, 3, 1])
                with f1:
                    new_status = st.selectbox(
                        "Project Progress",
                        options=list(VALID_PROJECT_STATUSES),
                        index=VALID_PROJECT_STATUSES.index(proj.status),
                        format_func=lambda v: v.replace("_", " ").title(),
                    )
                with f2:
                    notes = st.text_input(
                        "Submission / Reflection Notes",
                        value=proj.submission_notes,
                        placeholder="Repository link, key learnings, or summary...",
                    )
                with f3:
                    st.write("")
                    st.write("")
                    save_proj = st.form_submit_button("Save")

            if save_proj:
                project_agent.update_project_status(
                    student_id=student.id,
                    project_id=proj.project_id,
                    status=new_status,
                    submission_notes=notes,
                )
                motivation.record_study_activity(student.id)
                motivation.evaluate_and_award_milestones(student.id)
                st.success(f"Updated {proj.project_id} to '{new_status}'.")
                st.rerun()


if __name__ == "__main__":
    main()
