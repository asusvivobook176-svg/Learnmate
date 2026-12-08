"""Streamlit page: Personalized Roadmap (5-Part Explainability, Recovery Accept/Reject, Feedback)."""

from __future__ import annotations

import json
from collections import defaultdict

import streamlit as st

from agents.coach_agent import CoachAgent
from agents.explainer_agent import ExplainerAgent
from agents.planner_agent import PlannerAgent, PlannerError
from agents.recovery_agent import RoadmapRecoveryAgent
from core.domains import get_domain, list_domains
from core.motivation import MotivationService
from core.skill_analyzer import SkillAnalyzer
from core.ui_context import get_db_manager, require_authenticated_student
from services.orchestrate_coordinator import OrchestrationStateMachine, WorkflowState


st.set_page_config(
    page_title="Personalized Roadmap | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Personalized Learning Roadmap")
    st.write(
        "Prerequisite-validated weekly course pathways with 5-part explainable recommendations, "
        "bilingual English and Tamil rationales, and supportive schedule recovery."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    skill_analyzer = SkillAnalyzer(db)
    planner_agent = PlannerAgent(db)
    explainer_agent = ExplainerAgent()
    coach_agent = CoachAgent(db, explainer=explainer_agent)
    recovery_agent = RoadmapRecoveryAgent(db, explainer=explainer_agent)
    orchestrator = OrchestrationStateMachine(db)
    motivation = MotivationService(db)

    available_domains = [
        get_domain(d_id) for d_id in student.interests if get_domain(d_id) is not None
    ] or list_domains(active_only=True)
    domain_options = {d.display_name: d.domain_id for d in available_domains if d is not None}

    col_d, col_lang = st.columns([3, 1])
    with col_d:
        selected_domain_name = st.selectbox("Select Domain", options=list(domain_options.keys()))
        domain_id = domain_options[selected_domain_name]

    with col_lang:
        lang_choice = st.selectbox(
            "Explanation Language",
            options=["Both (EN & TA)", "English", "Tamil / தமிழ்"],
            index=2 if student.preferred_language == "ta" else 0,
        )

    report = skill_analyzer.analyze_domain(student_id=student.id, domain_id=domain_id)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Career Readiness", f"{report.career_readiness_score:.1f}%")
    m2.metric("Readiness Tier", report.readiness_tier)
    m3.metric("Topic Skill Gaps", len(report.gap_topics))
    m4.metric("Weekly Study Budget", f"{student.weekly_study_hours:.1f} hrs/wk")

    if not report.assessed:
        st.info(
            "No completed adaptive assessment found for this domain yet. "
            "You can still generate a foundational roadmap, or complete Skill Assessment first for tighter personalization."
        )

    # Recovery Proposal Check & Accept/Reject Human Control
    pending_proposal = db.get_latest_proposed_roadmap(student_id=student.id, domain_id=domain_id)
    if pending_proposal is not None:
        with st.container(border=True):
            st.warning(
                f"Supportive Recovery Plan Proposed (Version {pending_proposal['version']}): "
                f"{pending_proposal['proposal_notes'] or pending_proposal['summary_explanation']}"
            )
            acc_col, rej_col = st.columns(2)
            with acc_col:
                if st.button("Accept Recovery Plan", type="primary", use_container_width=True):
                    recovery_agent.accept_recovery_plan(student.id, int(pending_proposal["id"]))
                    st.success("Recovery plan accepted and activated. All completed modules preserved.")
                    st.rerun()
            with rej_col:
                if st.button("Keep Current Plan", use_container_width=True):
                    recovery_agent.reject_recovery_plan(student.id, int(pending_proposal["id"]))
                    st.info("Recovery proposal declined. Your existing active pathway remains unchanged.")
                    st.rerun()

    col_gen, col_rec = st.columns(2)
    with col_gen:
        if st.button("Generate / Refresh Personalized Roadmap", type="primary", use_container_width=True):
            try:
                with st.spinner("Validating prerequisites and generating 5-part explanations..."):
                    outcome = orchestrator.execute_agent_step(
                        student_id=student.id,
                        agent_name="PlannerAgent",
                        workflow_state=WorkflowState.PLANNING,
                        skill_name="generateLearningRoadmap",
                        payload={"student_id": student.id, "domain_id": domain_id},
                        local_handler=lambda: planner_agent.generate_roadmap(
                            student_id=student.id, domain_id=domain_id
                        ),
                        dedupe_window_seconds=2,
                    )
                    generated = outcome.payload
                    if generated is None:
                        st.info("Roadmap generation was recently completed. Refreshing view.")
                        st.rerun()

                    skill_map = {d.topic: d for d in report.topic_details}
                    source_label = ""
                    rows = db.list_roadmap_items(generated.roadmap_id)
                    for row in rows:
                        topic_detail = skill_map.get(str(row["topic"]))
                        has_gap = topic_detail.has_skill_gap if topic_detail else True
                        prof_score = topic_detail.proficiency_score if topic_detail else 0.0
                        prereqs = json.loads(str(row["prerequisites_json"] or "[]"))
                        unlocks = json.loads(str(row.get("satisfies_prereqs_for_json") or "[]"))
                        postponed_note = str(row.get("postponed_reason") or "")

                        detailed = explainer_agent.explain_course_recommendation_detailed(
                            student_name=student.full_name,
                            career_goal=student.career_goal,
                            course_title=str(row["title"]),
                            topic=str(row["topic"]),
                            difficulty=str(row["difficulty"]),
                            duration_hours=float(row["duration_hours"]),
                            prerequisites=prereqs,
                            unlocks_courses=unlocks,
                            has_skill_gap=has_gap,
                            proficiency_score=prof_score,
                            postponed_note=postponed_note,
                        )
                        source_label = detailed.source_label
                        db.update_roadmap_item_explanations(
                            item_id=int(row["item_id"]),
                            rationale_en=detailed.explanation_en,
                            rationale_ta=detailed.explanation_ta,
                        )
                    st.session_state["last_explainer_source"] = source_label
                    st.session_state[f"postponed_{domain_id}"] = [
                        {"course_id": p.course_id, "title": p.title, "topic": p.topic, "reason": p.reason}
                        for p in generated.postponed_courses
                    ]
                    motivation.evaluate_and_award_milestones(student.id)
                st.success(f"Roadmap v{generated.version} generated successfully.")
                st.rerun()
            except PlannerError as exc:
                st.error(str(exc))

    with col_rec:
        if st.button("Check Schedule & Propose Recovery Plan", use_container_width=True):
            active_existing = db.get_active_roadmap(student_id=student.id, domain_id=domain_id)
            if not active_existing:
                st.info("Generate a roadmap first before checking for recovery adjustments.")
            else:
                proposal = recovery_agent.propose_recovery_plan(
                    student_id=student.id, domain_id=domain_id
                )
                st.info(proposal.check_result.supportive_message)
                st.rerun()

    active_roadmap = db.get_active_roadmap(student_id=student.id, domain_id=domain_id)
    if not active_roadmap:
        st.info("Click 'Generate / Refresh Personalized Roadmap' to build your weekly course pathway.")
        return

    st.divider()
    st.subheader(
        f"Active Pathway (Version {active_roadmap['version']} — "
        f"{float(active_roadmap['total_hours']):.0f} hrs across {active_roadmap['estimated_weeks']} week(s))"
    )
    st.write(active_roadmap["summary_explanation"])
    if active_roadmap.get("target_completion_date"):
        st.caption(f"Projected Target Completion Date: {active_roadmap['target_completion_date']}")

    explainer_source = st.session_state.get("last_explainer_source")
    if explainer_source:
        st.caption(f"Explanation Engine: {explainer_source}")

    items = db.list_roadmap_items(int(active_roadmap["id"]))
    progress_by_course = {
        str(p["course_id"]): p for p in db.get_student_progress(student.id)
    }

    by_week: dict[int, list[dict]] = defaultdict(list)
    for item in items:
        by_week[int(item["scheduled_week"])].append(item)

    for week_num in sorted(by_week.keys()):
        week_heading = "Completed & Preserved Modules" if week_num == 0 else f"Week {week_num}"
        st.markdown(f"### {week_heading}")

        for item in by_week[week_num]:
            course_id = str(item["course_id"])
            prereqs = json.loads(str(item["prerequisites_json"] or "[]"))
            unlocks = json.loads(str(item.get("satisfies_prereqs_for_json") or "[]"))
            prog = progress_by_course.get(course_id, {})
            current_status = str(
                prog.get("status")
                or ("completed" if item["is_locked_completed"] else "not_started")
            )

            with st.container(border=True):
                top_l, top_r = st.columns([4, 1])
                with top_l:
                    st.markdown(f"**{item['sequence_order']}. {item['title']}** (`{course_id}`)")
                    due_label = f"  |  Due: {item['due_date']}" if item.get("due_date") else ""
                    unlock_label = f"  |  Unlocks: {', '.join(unlocks)}" if unlocks else ""
                    st.caption(
                        f"Topic: {item['topic']}  |  Level: {str(item['difficulty']).capitalize()}  |  "
                        f"Duration: {float(item['duration_hours']):.1f}h  |  Provider: {item['provider']}  |  "
                        f"Prerequisites: {', '.join(prereqs) if prereqs else 'None'}{unlock_label}{due_label}"
                    )
                with top_r:
                    st.link_button("Open Course", str(item["source_url"]), use_container_width=True)

                st.write(item["description"])

                if lang_choice in ("Both (EN & TA)", "English") and item["rationale_en"]:
                    st.markdown(f"**5-Part Recommendation Rationale (EN):** {item['rationale_en']}")
                if lang_choice in ("Both (EN & TA)", "Tamil / தமிழ்") and item["rationale_ta"]:
                    st.markdown(f"**பரிந்துரை காரணம் (TA):** {item['rationale_ta']}")

                c_status, c_hours, c_btn, c_rate = st.columns([2, 1, 1, 2])
                status_options = ["not_started", "in_progress", "completed", "needs_review"]
                with c_status:
                    new_status = st.selectbox(
                        "Module Status",
                        options=status_options,
                        index=status_options.index(current_status) if current_status in status_options else 0,
                        key=f"status_{active_roadmap['id']}_{course_id}",
                    )
                with c_hours:
                    hours_val = st.number_input(
                        "Hours Spent",
                        min_value=0.0,
                        max_value=200.0,
                        value=float(prog.get("hours_spent") or 0.0),
                        step=0.5,
                        key=f"hours_{active_roadmap['id']}_{course_id}",
                    )
                with c_btn:
                    st.write("")
                    st.write("")
                    if st.button("Save Progress", key=f"save_prog_{active_roadmap['id']}_{course_id}"):
                        coach_agent.update_module_status(
                            student_id=student.id,
                            course_id=course_id,
                            status=new_status,
                            hours_spent=hours_val,
                            roadmap_id=int(active_roadmap["id"]),
                        )
                        motivation.record_study_activity(student.id)
                        motivation.evaluate_and_award_milestones(student.id)
                        st.success(f"Saved status '{new_status}' for {course_id}.")
                        st.rerun()
                with c_rate:
                    rating_choice = st.selectbox(
                        "Recommendation Feedback",
                        options=["helpful", "not_relevant", "needs_adjustment"],
                        format_func=lambda v: v.replace("_", " ").title(),
                        key=f"rec_rate_{active_roadmap['id']}_{course_id}",
                    )
                    if st.button("Rate Course Fit", key=f"save_rate_{active_roadmap['id']}_{course_id}"):
                        db.save_recommendation_feedback(
                            student_id=student.id,
                            course_id=course_id,
                            rating=rating_choice,
                            roadmap_id=int(active_roadmap["id"]),
                        )
                        st.success("Saved recommendation feedback.")

    postponed = st.session_state.get(f"postponed_{domain_id}", [])
    if postponed:
        with st.expander(f"Why Other Courses Were Skipped or Postponed ({len(postponed)})"):
            for entry in postponed:
                st.markdown(f"- **{entry['course_id']} — {entry['title']}** ({entry['topic']}): {entry['reason']}")


if __name__ == "__main__":
    main()
