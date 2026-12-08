"""Streamlit page: Learning Analytics Dashboard with Interactive Plotly Visualizations."""

from __future__ import annotations

import json

import plotly.graph_objects as go
import streamlit as st

from core.analytics import AnalyticsService
from core.ui_context import get_db_manager, require_authenticated_student


st.set_page_config(
    page_title="Learning Analytics | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Learning Analytics Dashboard")
    st.write(
        "Real-time metrics for module completion, study hours, skill development, "
        "assessment trends, spaced retention, projects, and multi-agent workflow history."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    analytics = AnalyticsService(db)
    details = analytics.get_detailed_analytics(student.id)
    summary = details.summary

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Completed Modules", summary.completed_modules)
    m2.metric("Pending Modules", details.pending_modules)
    m3.metric("Hours Logged", f"{summary.total_hours_logged:.1f}h")
    m4.metric("Projects Shipped", details.completed_projects)
    m5.metric("Completed Revisions", details.completed_revisions)
    m6.metric("Avg Retention Delta", f"{details.average_retention_delta:+.1f}%")

    c_left, c_right = st.columns(2)
    with c_left:
        breakdown = details.module_breakdown
        fig_mod = go.Figure(
            go.Pie(
                labels=list(breakdown.keys()),
                values=list(breakdown.values()),
                hole=0.45,
                marker=dict(colors=["#16a34a", "#2563eb", "#d97706", "#94a3b8"]),
            )
        )
        fig_mod.update_layout(title="Module Completion Breakdown", height=360)
        st.plotly_chart(fig_mod, use_container_width=True)

    with c_right:
        if details.assessment_trend:
            fig_trend = go.Figure(
                go.Scatter(
                    x=[f"Attempt #{t['attempt']} ({t['domain_id']})" for t in details.assessment_trend],
                    y=[t["overall_score"] for t in details.assessment_trend],
                    mode="lines+markers",
                    line=dict(color="#1d4ed8", width=3),
                    marker=dict(size=9),
                )
            )
            fig_trend.update_layout(
                title="Adaptive Assessment Score Progression",
                yaxis=dict(range=[0, 100], title="Overall Score (%)"),
                height=360,
            )
            st.plotly_chart(fig_trend, use_container_width=True)
        else:
            st.info("Complete an adaptive assessment to chart score progression over time.")

    st.subheader("Skill Development Across Assessed Topics")
    all_topics = []
    all_scores = []
    for report in summary.domain_reports:
        for detail in report.topic_details:
            all_topics.append(f"{detail.topic} ({report.domain_name})")
            all_scores.append(detail.proficiency_score)

    if all_topics:
        fig_skills = go.Figure(
            go.Bar(
                x=all_scores,
                y=all_topics,
                orientation="h",
                marker_color=["#16a34a" if s >= 70 else "#2563eb" for s in all_scores],
                text=[f"{s:.0f}%" for s in all_scores],
                textposition="auto",
            )
        )
        fig_skills.update_layout(
            xaxis=dict(range=[0, 100], title="Proficiency (%)"),
            height=max(320, len(all_topics) * 34),
            margin=dict(l=20, r=20, t=30, b=30),
        )
        st.plotly_chart(fig_skills, use_container_width=True)

    st.divider()
    col_hist, col_logs = st.columns(2)
    with col_hist:
        st.subheader("Roadmap Replanning Timeline")
        if not details.replanning_events:
            st.caption("No roadmap replanning events recorded yet.")
        else:
            for event in details.replanning_events:
                preserved = json.loads(str(event["preserved_course_ids_json"] or "[]"))
                st.markdown(
                    f"- **Roadmap #{event['new_roadmap_id']}** ({event['created_at']}): "
                    f"{event['trigger_reason']} (Preserved: {', '.join(preserved) if preserved else 'None'})"
                )

    with col_logs:
        st.subheader("Agent & watsonx Orchestrate Audit Log")
        if not details.recent_agent_logs:
            st.caption("No orchestrated agent steps logged yet.")
        else:
            log_rows = [
                {
                    "Agent": row["agent_name"],
                    "State": row["workflow_state"],
                    "Mode": row["execution_mode"],
                    "Status": row["status"],
                    "Duration (ms)": round(float(row["duration_ms"]), 1),
                    "Timestamp": row["created_at"],
                }
                for row in details.recent_agent_logs
            ]
            st.dataframe(log_rows, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
