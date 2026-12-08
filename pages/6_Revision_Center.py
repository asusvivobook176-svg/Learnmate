"""Streamlit page: Revision Center (Knowledge Retention & Spaced Revision Quizzes)."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from agents.revision_agent import RevisionAgent
from core.domains import get_domain, list_domains
from core.motivation import MotivationService
from core.ui_context import get_db_manager, require_authenticated_student


st.set_page_config(
    page_title="Revision Center | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Knowledge Retention & Revision Center")
    st.write(
        "Reinforce completed topics and strengthen weak areas through spaced-repetition "
        "mini-quizzes and retention improvement tracking."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    revision_agent = RevisionAgent(db)
    motivation = MotivationService(db)

    available_domains = [
        get_domain(d_id) for d_id in student.interests if get_domain(d_id) is not None
    ] or list_domains(active_only=True)
    domain_options = {d.display_name: d.domain_id for d in available_domains if d is not None}

    selected_domain_name = st.selectbox("Select Domain", options=list(domain_options.keys()))
    domain_id = domain_options[selected_domain_name]

    if st.button("Sync / Schedule Spaced Revisions", type="primary"):
        added = revision_agent.sync_revision_schedule(student_id=student.id, domain_id=domain_id)
        if added > 0:
            st.success(f"Scheduled {added} spaced revision check(s) from your skills and completed modules.")
        else:
            st.info("Revision schedule is already up to date for this domain.")
        st.rerun()

    summary = revision_agent.get_retention_summary(student_id=student.id, domain_id=domain_id)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Pending Revisions", summary.pending_count)
    m2.metric("Due Now", summary.due_now_count)
    m3.metric("Completed Reviews", summary.completed_count)
    m4.metric("Avg Retention Delta", f"{summary.average_retention_delta:+.1f}%")

    if summary.topics_needing_reinforcement:
        st.info(
            "Topics queued for reinforcement: "
            + ", ".join(summary.topics_needing_reinforcement)
        )

    st.subheader("Scheduled Revision Checks")
    if not summary.pending_items:
        st.caption(
            "No pending revision tasks for this domain yet. Click 'Sync / Schedule Spaced Revisions' after assessment or module completion."
        )
    else:
        for rev in summary.pending_items:
            rev_id = int(rev["id"])
            topic = str(rev["topic"])
            with st.container(border=True):
                st.markdown(
                    f"**{topic}**  |  Stage {rev['interval_stage']}  |  "
                    f"Due: {rev['due_date']}  |  Baseline Score: {float(rev['pre_revision_score']):.0f}%"
                )
                questions = revision_agent.build_revision_quiz(
                    domain_id=domain_id, topic=topic, num_questions=2
                )
                with st.form(key=f"rev_form_{rev_id}"):
                    answers = {}
                    for q in questions:
                        answers[q.question_id] = st.radio(
                            q.prompt,
                            options=list(q.options),
                            index=None,
                            key=f"rev_q_{rev_id}_{q.question_id}",
                        )
                    submitted = st.form_submit_button("Submit Revision Check")

                if submitted:
                    if any(val is None for val in answers.values()):
                        st.warning("Please answer all revision questions before submitting.")
                    else:
                        result = revision_agent.submit_revision_quiz(
                            student_id=student.id,
                            revision_id=rev_id,
                            questions=questions,
                            selected_answers={k: str(v) for k, v in answers.items()},
                        )
                        motivation.record_study_activity(student.id)
                        motivation.evaluate_and_award_milestones(student.id)
                        st.success(
                            f"{result.feedback_message} "
                            f"(Score: {result.post_score:.0f}%, Delta: {result.score_delta:+.1f}%)"
                        )
                        st.rerun()

    st.divider()
    st.subheader("Retention Improvement History")
    if not summary.completed_items:
        st.caption("Complete a spaced revision mini-quiz to view pre- vs post-revision retention gains.")
    else:
        topics = [f"{r['topic']} (#{r['id']})" for r in summary.completed_items]
        pre_vals = [float(r["pre_revision_score"]) for r in summary.completed_items]
        post_vals = [float(r.get("post_revision_score") or 0.0) for r in summary.completed_items]

        fig = go.Figure()
        fig.add_trace(go.Bar(name="Pre-Revision Score", x=topics, y=pre_vals, marker_color="#94a3b8"))
        fig.add_trace(go.Bar(name="Post-Revision Score", x=topics, y=post_vals, marker_color="#059669"))
        fig.update_layout(
            barmode="group",
            title="Knowledge Retention Improvement",
            yaxis=dict(range=[0, 100], title="Score (%)"),
            height=360,
        )
        st.plotly_chart(fig, use_container_width=True)


if __name__ == "__main__":
    main()
