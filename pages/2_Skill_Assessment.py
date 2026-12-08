"""Streamlit page: Skill Assessment (Anti-Repeat Adaptive Engine & Diagnostic Summary)."""

from __future__ import annotations

import streamlit as st

from agents.assessment_agent import (
    QUESTIONS_PER_ASSESSMENT,
    AssessmentAgent,
    AssessmentBankError,
)
from core.domains import get_domain, list_domains
from core.motivation import MotivationService
from core.ui_context import get_db_manager, require_authenticated_student
from database.db_manager import DatabaseManager


st.set_page_config(
    page_title="Skill Assessment | LearnMate",
    layout="wide",
)


def render_saved_skills(db: DatabaseManager, student_id: int, domain_id: str) -> None:
    """Display persisted topic-wise skill estimates, confidence, and gaps."""
    skills = db.get_student_skills(student_id=student_id, domain_id=domain_id)
    if not skills:
        return

    st.subheader("Topic-Wise Skill Profile & Confidence")
    gap_count = sum(1 for row in skills if int(row["has_skill_gap"]) == 1)
    avg_score = round(sum(float(row["proficiency_score"]) for row in skills) / len(skills), 1)
    avg_conf = round(sum(float(row.get("confidence_score") or 60.0) for row in skills) / len(skills), 1)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Topics Evaluated", len(skills))
    m2.metric("Average Proficiency", f"{avg_score}%")
    m3.metric("Estimate Confidence", f"{avg_conf}%")
    m4.metric("Identified Skill Gaps", gap_count)

    table_rows = [
        {
            "Topic": row["topic"],
            "Assessed Level": str(row["estimated_level"]).capitalize(),
            "Manual Override": str(row.get("manual_override_level") or "None").capitalize(),
            "Proficiency": f"{float(row['proficiency_score']):.0f}%",
            "Confidence": f"{float(row.get('confidence_score') or 60.0):.0f}%",
            "Gap Status": "Gap Identified" if int(row["has_skill_gap"]) == 1 else "On Track",
        }
        for row in skills
    ]
    st.dataframe(table_rows, use_container_width=True, hide_index=True)


def main() -> None:
    st.title("Adaptive Skill Assessment")
    st.write(
        "Answer six adaptive questions per domain covering every core skill area. "
        "Question difficulty adapts dynamically to your answers while avoiding recently repeated items."
    )

    try:
        db = get_db_manager()
        assessment_agent = AssessmentAgent(db)
    except (AssessmentBankError, Exception) as exc:
        st.error(f"Assessment initialization failed: {exc}")
        return

    student = require_authenticated_student(db)
    if student is None:
        return

    available_domains = [
        get_domain(d_id) for d_id in student.interests if get_domain(d_id) is not None
    ] or list_domains(active_only=True)
    domain_options = {d.display_name: d.domain_id for d in available_domains if d is not None}

    selected_domain_name = st.selectbox(
        "Select Domain to Assess",
        options=list(domain_options.keys()),
    )
    domain_id = domain_options[selected_domain_name]

    session_key = f"assessment_id_{student.id}_{domain_id}"
    feedback_key = f"last_feedback_{student.id}_{domain_id}"

    active_assessment_id = st.session_state.get(session_key)
    if active_assessment_id is None:
        latest_in_progress = db.get_latest_assessment(
            student_id=student.id, domain_id=domain_id, completed_only=False
        )
        if latest_in_progress and latest_in_progress["status"] == "in_progress":
            active_assessment_id = int(latest_in_progress["id"])
            st.session_state[session_key] = active_assessment_id

    if active_assessment_id is None:
        if st.button(f"Start 6-Question Adaptive Assessment ({selected_domain_name})", type="primary"):
            new_id = assessment_agent.start_assessment(student_id=student.id, domain_id=domain_id)
            st.session_state[session_key] = new_id
            st.session_state.pop(feedback_key, None)
            st.rerun()
    else:
        assessment_row = db.get_assessment(active_assessment_id)
        if assessment_row and assessment_row["status"] == "in_progress":
            prior_answers = db.list_assessment_answers(active_assessment_id)
            question = assessment_agent.get_next_question(
                assessment_id=active_assessment_id,
                starting_experience=student.experience_level,
            )

            if question is not None:
                step_num = len(prior_answers) + 1
                st.progress(
                    (step_num - 1) / QUESTIONS_PER_ASSESSMENT,
                    text=f"Question {step_num} of {QUESTIONS_PER_ASSESSMENT}",
                )

                last_fb = st.session_state.get(feedback_key)
                if last_fb:
                    if last_fb["is_correct"]:
                        st.success(last_fb["message"])
                    else:
                        st.info(last_fb["message"])

                with st.container(border=True):
                    st.caption(
                        f"Topic: {question.topic}  |  "
                        f"Adapted Difficulty: {question.difficulty.capitalize()}  |  "
                        f"Question ID: {question.question_id}"
                    )
                    st.markdown(f"#### {question.prompt}")

                    with st.form(key=f"q_form_{active_assessment_id}_{question.question_id}"):
                        selected_option = st.radio(
                            "Choose the best answer:",
                            options=list(question.options),
                            index=None,
                        )
                        submit_btn = st.form_submit_button("Submit Answer", type="primary")

                    if submit_btn:
                        if selected_option is None:
                            st.warning("Please select an option before submitting.")
                        else:
                            is_correct, summary = assessment_agent.submit_answer(
                                assessment_id=active_assessment_id,
                                question=question,
                                selected_option=selected_option,
                            )
                            st.session_state[feedback_key] = {
                                "is_correct": is_correct,
                                "message": (
                                    f"Correct! {question.explanation}"
                                    if is_correct
                                    else f"Not quite. {question.explanation}"
                                ),
                            }
                            if summary is not None:
                                st.session_state.pop(session_key, None)
                                mot = MotivationService(db)
                                mot.record_study_activity(student.id)
                                mot.evaluate_and_award_milestones(student.id)
                            st.rerun()
        else:
            st.session_state.pop(session_key, None)
            st.rerun()

    st.divider()
    render_saved_skills(db, student_id=student.id, domain_id=domain_id)

    latest_completed = db.get_latest_assessment(
        student_id=student.id, domain_id=domain_id, completed_only=True
    )
    if latest_completed and active_assessment_id is None:
        diag = assessment_agent.get_diagnostic_summary(int(latest_completed["id"]))
        if diag is not None:
            with st.container(border=True):
                st.markdown("**Transparent Assessment Summary**")
                st.write(diag.narrative_summary)
                st.caption(
                    f"Strong Topics: {', '.join(diag.strong_topics) if diag.strong_topics else 'None yet'} | "
                    f"Weak Topics: {', '.join(diag.weak_topics) if diag.weak_topics else 'None'}"
                )
        if st.button("Retake Adaptive Assessment"):
            new_id = assessment_agent.start_assessment(student_id=student.id, domain_id=domain_id)
            st.session_state[session_key] = new_id
            st.session_state.pop(feedback_key, None)
            st.rerun()


if __name__ == "__main__":
    main()
