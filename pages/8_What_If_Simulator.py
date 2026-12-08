"""Streamlit page: What-If Roadmap Simulator (Non-Mutating Commitment Comparison)."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from core.domains import get_domain, list_domains
from core.simulator import RoadmapSimulator
from core.ui_context import get_db_manager, require_authenticated_student


st.set_page_config(
    page_title="What-If Simulator | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("What-If Roadmap Simulator")
    st.write(
        "Compare different weekly study commitments side by side to see how they affect "
        "completion duration, weekly workload, course pacing, revision time, and project milestones. "
        "Simulations do not modify your active saved roadmap."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    simulator = RoadmapSimulator(db)
    available_domains = [
        get_domain(d_id) for d_id in student.interests if get_domain(d_id) is not None
    ] or list_domains(active_only=True)
    domain_options = {d.display_name: d.domain_id for d in available_domains if d is not None}

    c1, c2, c3 = st.columns([2, 2, 1])
    with c1:
        selected_domain_name = st.selectbox("Select Domain", options=list(domain_options.keys()))
        domain_id = domain_options[selected_domain_name]
    with c2:
        candidate_hours = st.multiselect(
            "Weekly Hour Scenarios to Compare",
            options=[3.0, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 20.0],
            default=sorted({4.0 if 4.0 not in (student.weekly_study_hours,) else 5.0, float(student.weekly_study_hours), 12.0, 16.0})[:4],
        )
    with c3:
        include_revision = st.checkbox("Reserve Spaced Revision Time (15%)", value=True)

    if not candidate_hours:
        st.warning("Select at least one weekly hour commitment to run a comparison.")
        return

    report = simulator.simulate_scenarios(
        student_id=student.id,
        domain_id=domain_id,
        weekly_hours_options=candidate_hours,
        include_revision_time=include_revision,
    )

    labels = [f"{s.weekly_hours:.0f}h/wk" for s in report.scenarios]
    weeks_vals = [s.estimated_weeks for s in report.scenarios]
    util_vals = [s.weekly_utilization_percent for s in report.scenarios]

    chart_l, chart_r = st.columns(2)
    with chart_l:
        fig_weeks = go.Figure(
            go.Bar(x=labels, y=weeks_vals, marker_color="#1d4ed8", text=weeks_vals, textposition="auto")
        )
        fig_weeks.update_layout(
            title="Estimated Completion Duration (Weeks)",
            yaxis_title="Weeks",
            height=340,
        )
        st.plotly_chart(fig_weeks, use_container_width=True)

    with chart_r:
        fig_util = go.Figure(
            go.Bar(
                x=labels,
                y=util_vals,
                marker_color="#059669",
                text=[f"{u:.0f}%" for u in util_vals],
                textposition="auto",
            )
        )
        fig_util.update_layout(
            title="Weekly Schedule Utilization (%)",
            yaxis=dict(range=[0, 105], title="Utilization (%)"),
            height=340,
        )
        st.plotly_chart(fig_util, use_container_width=True)

    st.subheader("Scenario Comparison Matrix")
    matrix_rows = [
        {
            "Weekly Commitment": f"{s.weekly_hours:.1f} hrs/wk",
            "Workload Profile": s.workload_label,
            "Course Hours / Wk": f"{s.effective_course_hours_per_week:.1f}h",
            "Revision Allowance / Wk": f"{s.revision_hours_per_week:.1f}h",
            "Remaining Course Hours": f"{s.total_remaining_hours:.1f}h",
            "Estimated Weeks": s.estimated_weeks,
            "Projected Finish Date": s.projected_completion_date,
        }
        for s in report.scenarios
    ]
    st.dataframe(matrix_rows, use_container_width=True, hide_index=True)

    st.subheader("Detailed Simulated Schedule & Project Unlock Milestones")
    for s in report.scenarios:
        with st.expander(
            f"{s.weekly_hours:.1f} hrs/week ({s.workload_label}) — {s.estimated_weeks} week(s), Target Finish: {s.projected_completion_date}"
        ):
            st.markdown("**Prerequisite-Valid Course Schedule:**")
            course_table = [
                {
                    "Week": step.scheduled_week,
                    "Course ID": step.course_id,
                    "Title": step.title,
                    "Topic": step.topic,
                    "Duration": f"{step.duration_hours:.1f}h",
                }
                for step in s.course_steps
            ]
            if course_table:
                st.dataframe(course_table, use_container_width=True, hide_index=True)
            else:
                st.success("All recommended courses for this domain are already completed!")

            if s.project_milestones:
                st.markdown("**Projected Mini-Project Unlock Weeks:**")
                proj_table = [
                    {
                        "Unlock Week": pm.unlock_week,
                        "Project": f"{pm.project_id}: {pm.title}",
                        "Complexity": pm.complexity_level.capitalize(),
                        "Prerequisites": ", ".join(pm.prerequisite_courses) if pm.prerequisite_courses else "None",
                    }
                    for pm in s.project_milestones
                ]
                st.dataframe(proj_table, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
