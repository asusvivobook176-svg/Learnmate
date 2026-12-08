"""Streamlit page: Feedback and Settings (Coach, Skill Overrides, Catalog Intelligence, IBM Config)."""

from __future__ import annotations

import json

import streamlit as st

from agents.coach_agent import VALID_PACE_FEEDBACK, CoachAgent
from agents.skill_gap_agent import SkillGapAgent
from core.catalog_loader import (
    CatalogValidationError,
    audit_db_catalog,
    export_catalog_to_csv_text,
    export_catalog_to_json_text,
    load_courses_from_csv_text,
    load_courses_from_json_text,
    sync_records_to_db,
    verify_course_urls,
)
from core.config import load_config
from core.domains import get_domain, list_domains
from core.ui_context import get_db_manager, require_authenticated_student
from services.orchestrate_coordinator import OrchestrationStateMachine


st.set_page_config(
    page_title="Feedback and Settings | LearnMate",
    layout="wide",
)


def main() -> None:
    st.title("Feedback, Human Controls & Settings")
    st.write(
        "Submit module difficulty feedback, override AI skill estimates manually, review recommendation ratings, "
        "manage course catalog intelligence, and inspect IBM watsonx integration diagnostics."
    )

    db = get_db_manager()
    student = require_authenticated_student(db)
    if student is None:
        return

    config = load_config()
    coach_agent = CoachAgent(db)
    skill_gap_agent = SkillGapAgent(db)
    orchestrator = OrchestrationStateMachine(db)

    tab_coach, tab_override, tab_rec_fb, tab_catalog, tab_ibm = st.tabs(
        [
            "AI Coach & Replanning",
            "Skill Level Overrides",
            "Recommendation Feedback",
            "Course Catalog Intelligence",
            "IBM watsonx & Orchestrate",
        ]
    )

    available_domains = [
        get_domain(d_id) for d_id in student.interests if get_domain(d_id) is not None
    ] or list_domains(active_only=True)
    domain_options = {d.display_name: d.domain_id for d in available_domains if d is not None}

    with tab_coach:
        selected_domain_name = st.selectbox(
            "Domain for Coaching Feedback",
            options=list(domain_options.keys()),
            key="coach_domain_select",
        )
        domain_id = domain_options[selected_domain_name]
        active_roadmap = db.get_active_roadmap(student_id=student.id, domain_id=domain_id)
        if not active_roadmap:
            st.info("Generate a Personalized Roadmap first before submitting module feedback.")
        else:
            roadmap_items = db.list_roadmap_items(int(active_roadmap["id"]))
            course_choices = {
                f"{item['course_id']} — {item['title']}": str(item["course_id"])
                for item in roadmap_items
            }
            with st.form("coach_feedback_form"):
                selected_course_label = st.selectbox("Course Module", options=list(course_choices.keys()))
                c1, c2, c3 = st.columns(3)
                with c1:
                    difficulty_rating = st.slider("Difficulty (1 Easy – 5 Hard)", 1, 5, 3)
                with c2:
                    pace_feedback = st.selectbox(
                        "Schedule Pace",
                        options=list(VALID_PACE_FEEDBACK),
                        index=1,
                        format_func=lambda p: p.replace("_", " ").title(),
                    )
                with c3:
                    needs_help = st.checkbox("Request extra foundational support")
                comments = st.text_area("Coaching Notes", placeholder="Optional context...")
                submitted = st.form_submit_button("Submit Feedback & Run Coach Check", type="primary")

            if submitted:
                cid = course_choices[selected_course_label]
                if needs_help or difficulty_rating >= 4:
                    coach_agent.update_module_status(
                        student_id=student.id,
                        course_id=cid,
                        status="needs_review",
                        roadmap_id=int(active_roadmap["id"]),
                    )
                assessment, outcome = coach_agent.submit_feedback_and_check_replan(
                    student_id=student.id,
                    domain_id=domain_id,
                    course_id=cid,
                    difficulty_rating=difficulty_rating,
                    pace_feedback=pace_feedback,
                    needs_help=needs_help,
                    comments=comments,
                    module_status="needs_review" if (needs_help or difficulty_rating >= 4) else "in_progress",
                    auto_replan=True,
                )
                if outcome is not None:
                    st.warning(
                        f"Adjustment detected ({assessment.trigger_reason}). Replanned to v{outcome.new_roadmap.version} "
                        f"preserving {len(outcome.preserved_course_ids)} completed module(s)."
                    )
                    st.markdown(f"**EN:** {outcome.explanation.explanation_en}")
                    st.markdown(f"**TA:** {outcome.explanation.explanation_ta}")
                else:
                    st.success("Feedback recorded. Current pacing remains well aligned.")

    with tab_override:
        st.subheader("Correct AI Skill Estimates Manually")
        st.caption(
            "You stay in control: override any topic's estimated level if your real-world experience "
            "differs from your quiz score, or clear overrides at any time."
        )
        ov_domain_name = st.selectbox(
            "Domain", options=list(domain_options.keys()), key="override_domain_select"
        )
        ov_domain_id = domain_options[ov_domain_name]
        domain_obj = get_domain(ov_domain_id)
        topic_list = list(domain_obj.core_topics) if domain_obj else []

        if topic_list:
            with st.form("skill_override_form"):
                selected_topic = st.selectbox("Topic", options=topic_list)
                override_level = st.selectbox(
                    "Corrected Skill Level",
                    options=["novice", "beginner", "intermediate", "advanced"],
                    index=2,
                    format_func=lambda v: v.capitalize(),
                )
                reason = st.text_input(
                    "Reason for Override",
                    placeholder="e.g., Completed production project at internship",
                )
                c_save, c_clear = st.columns(2)
                save_ov = c_save.form_submit_button("Apply Manual Override", type="primary")
                clear_ov = c_clear.form_submit_button("Clear Override")

            if save_ov:
                skill_gap_agent.apply_skill_override(
                    student_id=student.id,
                    domain_id=ov_domain_id,
                    topic=selected_topic,
                    override_level=override_level,
                    reason=reason,
                )
                st.success(f"Applied manual override ({override_level}) for '{selected_topic}'.")
                st.rerun()
            if clear_ov:
                skill_gap_agent.clear_skill_override(
                    student_id=student.id,
                    domain_id=ov_domain_id,
                    topic=selected_topic,
                )
                st.info(f"Cleared manual override for '{selected_topic}'.")
                st.rerun()

        skills = db.get_student_skills(student_id=student.id, domain_id=ov_domain_id)
        if skills:
            st.dataframe(
                [
                    {
                        "Topic": s["topic"],
                        "Assessed Level": str(s["estimated_level"]).capitalize(),
                        "Assessed Score": f"{float(s['proficiency_score']):.0f}%",
                        "Manual Override": str(s.get("manual_override_level") or "None").capitalize(),
                        "Override Reason": s.get("override_reason") or "",
                    }
                    for s in skills
                ],
                use_container_width=True,
                hide_index=True,
            )

    with tab_rec_fb:
        st.subheader("Course Recommendation Feedback History")
        rec_feedback = db.list_recommendation_feedback(student.id)
        if not rec_feedback:
            st.info("Rate individual courses on your Personalized Roadmap page to see them logged here.")
        else:
            st.dataframe(
                [
                    {
                        "Course": f"{r['course_id']} — {r['course_title']}",
                        "Rating": str(r["rating"]).replace("_", " ").title(),
                        "Comment": r.get("comment") or "",
                        "Recorded At": r["created_at"],
                    }
                    for r in rec_feedback
                ],
                use_container_width=True,
                hide_index=True,
            )

    with tab_catalog:
        st.subheader("Course Catalog Intelligence")
        health = audit_db_catalog(db)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Catalog Courses", health.total_courses)
        c2.metric("Domains", len(health.domains_covered))
        c3.metric("Orphan Prerequisites", len(health.orphan_prerequisites))
        c4.metric("Integrity Status", "Valid" if health.is_valid else "Issues Found")

        if not health.is_valid:
            st.error(
                f"Catalog validation issue: {health.cycle_error} | "
                f"Duplicates: {health.duplicate_ids} | Orphans: {health.orphan_prerequisites}"
            )

        exp_l, exp_r = st.columns(2)
        with exp_l:
            st.download_button(
                "Export Catalog CSV",
                data=export_catalog_to_csv_text(db),
                file_name="learnmate_courses.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with exp_r:
            st.download_button(
                "Export Catalog JSON",
                data=export_catalog_to_json_text(db),
                file_name="learnmate_courses.json",
                mime="application/json",
                use_container_width=True,
            )

        uploaded = st.file_uploader("Import / Validate Additional Catalog (CSV or JSON)", type=["csv", "json"])
        if uploaded is not None:
            raw_text = uploaded.read().decode("utf-8")
            try:
                if uploaded.name.lower().endswith(".json"):
                    imported = load_courses_from_json_text(raw_text)
                else:
                    imported = load_courses_from_csv_text(raw_text)
                synced = sync_records_to_db(db, imported)
                st.success(f"Validated and imported {synced} course(s) from {uploaded.name}.")
                st.rerun()
            except (CatalogValidationError, Exception) as exc:
                st.error(f"Catalog validation failed: {exc}")

        if st.button("Verify Course Source URL Reachability"):
            with st.spinner("Running SSRF-safe HTTP HEAD checks..."):
                url_results = verify_course_urls(db, timeout_seconds=5)
            st.dataframe(
                [
                    {
                        "Course ID": r.course_id,
                        "URL": r.source_url,
                        "Reachable": "Yes" if r.reachable else "No",
                        "HTTP Status": r.status_code if r.status_code is not None else "-",
                        "Detail": r.detail,
                    }
                    for r in url_results
                ],
                use_container_width=True,
                hide_index=True,
            )

    with tab_ibm:
        st.subheader("IBM watsonx.ai & watsonx Orchestrate Diagnostics")
        d1, d2, d3 = st.columns(3)
        d1.metric("IBM watsonx.ai", "Configured" if config.has_ibm_credentials else "Offline Fallback")
        d2.metric("Granite Model ID", config.watsonx_granite_model_id)
        d3.metric(
            "watsonx Orchestrate",
            "Configured" if config.has_orchestrate_config else "Local State Machine",
        )
        skill_spec = json.dumps(orchestrator.build_orchestrate_skill_spec(), indent=2)
        st.download_button(
            "Download watsonx Orchestrate OpenAPI 3.0 Skill Spec",
            data=skill_spec,
            file_name="learnmate_orchestrate_skills.json",
            mime="application/json",
        )


if __name__ == "__main__":
    main()
