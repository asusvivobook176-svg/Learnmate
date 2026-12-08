"""Streamlit page: Skill Gap Analysis with Interactive Plotly Radar Chart."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from agents.skill_gap_agent import SkillGapAgent
from core.ui_context import get_db_manager, require_authenticated_student


st.set_page_config(
    page_title="Skill Gap Analysis | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Skill Gap Radar & Analysis")
    st.write(
        "Compare your current assessed skills (including any manual learner overrides) "
        "against target industry role requirements."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    skill_gap_agent = SkillGapAgent(db)
    roles = skill_gap_agent.list_roles()
    default_role = skill_gap_agent.resolve_role_for_student(student_id=student.id)

    role_labels = {f"{r.role_title} ({r.domain_id})": r.role_id for r in roles}
    default_label = next(
        (lbl for lbl, rid in role_labels.items() if rid == default_role.role_id),
        list(role_labels.keys())[0],
    )

    selected_label = st.selectbox(
        "Target Career Benchmark",
        options=list(role_labels.keys()),
        index=list(role_labels.keys()).index(default_label),
    )
    role_id = role_labels[selected_label]

    radar = skill_gap_agent.analyze_radar(student_id=student.id, role_id=role_id)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Target Role Match", f"{radar.overall_match_percent:.1f}%")
    m2.metric("Existing / Developing", len(radar.existing_skills))
    m3.metric("Missing Skills", len(radar.missing_skills))
    m4.metric("Prioritized Gaps", len(radar.gap_skills))

    st.caption(radar.role_description)

    topics = [c.topic for c in radar.topic_comparisons]
    current_scores = [c.effective_score for c in radar.topic_comparisons]
    target_scores = [c.target_score for c in radar.topic_comparisons]

    col_radar, col_bar = st.columns(2)
    with col_radar:
        fig_radar = go.Figure()
        fig_radar.add_trace(
            go.Scatterpolar(
                r=target_scores + [target_scores[0]],
                theta=topics + [topics[0]],
                fill="toself",
                name="Target Role Requirement",
                line=dict(color="#1d4ed8"),
            )
        )
        fig_radar.add_trace(
            go.Scatterpolar(
                r=current_scores + [current_scores[0]],
                theta=topics + [topics[0]],
                fill="toself",
                name="Your Current Skill",
                line=dict(color="#059669"),
            )
        )
        fig_radar.update_layout(
            polar=dict(radialaxis=dict(visible=True, range=[0, 100])),
            title="Skill Gap Radar",
            height=420,
            margin=dict(l=40, r=40, t=50, b=40),
        )
        st.plotly_chart(fig_radar, use_container_width=True)

    with col_bar:
        gap_deltas = [c.gap_delta for c in radar.topic_comparisons]
        fig_bar = go.Figure(
            go.Bar(
                x=gap_deltas,
                y=topics,
                orientation="h",
                marker_color=["#dc2626" if g > 0 else "#16a34a" for g in gap_deltas],
                text=[f"{g:.0f}% gap" if g > 0 else "Met" for g in gap_deltas],
                textposition="auto",
            )
        )
        fig_bar.update_layout(
            title="Topic Gap Magnitude (% Remaining to Target)",
            xaxis=dict(range=[0, 100], title="Gap Percentage"),
            height=420,
            margin=dict(l=20, r=20, t=50, b=40),
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    st.subheader("Topic Breakdown")
    rows = [
        {
            "Topic": c.topic,
            "Required Level": c.required_level.capitalize(),
            "Target Score": f"{c.target_score:.0f}%",
            "Effective Score": f"{c.effective_score:.0f}%",
            "Overridden": "Yes" if c.is_overridden else "No",
            "Gap Remaining": f"{c.gap_delta:.0f}%",
            "Status": c.status,
        }
        for c in radar.topic_comparisons
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.subheader("Recommended Next Learning Steps")
    if not radar.next_steps:
        st.success("All target career benchmarks for this role are currently satisfied!")
    else:
        for step in radar.next_steps:
            with st.container(border=True):
                st.markdown(
                    f"**{step.course_id} — {step.course_title}** "
                    f"({step.topic} | {step.difficulty.capitalize()} | {step.duration_hours:.0f}h)"
                )
                st.caption(step.reason)


if __name__ == "__main__":
    main()
