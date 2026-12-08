"""Streamlit page: Career Readiness Analyzer with Supporting Evidence."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from agents.career_readiness_agent import CareerReadinessAgent
from agents.skill_gap_agent import SkillGapAgent
from core.ui_context import get_db_manager, require_authenticated_student


st.set_page_config(
    page_title="Career Readiness | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Career Readiness Analyzer")
    st.write(
        "Evaluate how closely your demonstrated assessment scores, completed modules, "
        "and hands-on projects align with a target career role."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    skill_gap_agent = SkillGapAgent(db)
    readiness_agent = CareerReadinessAgent(db)

    roles = skill_gap_agent.list_roles()
    default_role = skill_gap_agent.resolve_role_for_student(student_id=student.id)
    role_labels = {f"{r.role_title} ({r.domain_id})": r.role_id for r in roles}
    default_label = next(
        (lbl for lbl, rid in role_labels.items() if rid == default_role.role_id),
        list(role_labels.keys())[0],
    )

    selected_label = st.selectbox(
        "Select Target Career Role",
        options=list(role_labels.keys()),
        index=list(role_labels.keys()).index(default_label),
    )
    role_id = role_labels[selected_label]

    report = readiness_agent.evaluate_readiness(student_id=student.id, role_id=role_id)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Career Readiness", f"{report.readiness_score:.1f}%")
    m2.metric("Readiness Tier", report.readiness_tier)
    m3.metric("Completed Courses", f"{report.completed_courses_count}/{report.total_domain_courses}")
    m4.metric("Completed Projects", report.completed_projects_count)

    st.caption(
        f"Score Composition: {report.skill_match_score:.1f}% weighted role skill match + "
        f"{report.practical_completion_bonus:.1f}% practical course/project evidence."
    )

    topics = [e.topic for e in report.topic_evidence]
    current_vals = [e.current_score for e in report.topic_evidence]
    target_vals = [e.target_score for e in report.topic_evidence]

    fig = go.Figure()
    fig.add_trace(go.Bar(name="Current Demonstrated", x=topics, y=current_vals, marker_color="#0f766e"))
    fig.add_trace(go.Bar(name="Role Target", x=topics, y=target_vals, marker_color="#94a3b8"))
    fig.update_layout(
        barmode="group",
        title=f"{report.role_title}: Demonstrated Proficiency vs Target",
        yaxis=dict(range=[0, 100], title="Score (%)"),
        height=380,
    )
    st.plotly_chart(fig, use_container_width=True)

    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader("What Remains to Be Learned")
        if not report.remaining_to_learn:
            st.success("All core requirements for this role meet or exceed target proficiency.")
        else:
            for item in report.remaining_to_learn:
                st.markdown(f"- {item}")

    with col_right:
        st.subheader("Verified Strengths")
        if not report.strengths_summary:
            st.info("Complete assessments, modules, or projects to establish verified topic strengths.")
        else:
            for item in report.strengths_summary:
                st.markdown(f"- {item}")

    st.subheader("Supporting Evidence by Topic")
    evidence_rows = [
        {
            "Topic": e.topic,
            "Current / Target": f"{e.current_score:.0f}% / {e.target_score:.0f}%",
            "Status": e.status,
            "Completed Courses": ", ".join(e.completed_courses) if e.completed_courses else "None yet",
            "Completed Projects": ", ".join(e.completed_projects) if e.completed_projects else "None yet",
            "Evidence Summary": e.evidence_summary,
        }
        for e in report.topic_evidence
    ]
    st.dataframe(evidence_rows, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
