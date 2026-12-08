"""LearnMate – Agentic Course Pathway Coach Dashboard Entry Point."""

from __future__ import annotations

import streamlit as st

from agents.recovery_agent import RoadmapRecoveryAgent
from agents.revision_agent import RevisionAgent
from core.analytics import AnalyticsService
from core.catalog_loader import CatalogValidationError
from core.config import load_config
from core.domains import list_domains
from core.logger import get_logger
from core.motivation import MotivationService
from core.ui_context import get_db_manager, render_sidebar_session
from database.db_manager import DatabaseError, DatabaseManager
from services.orchestrate_coordinator import OrchestrationStateMachine


st.set_page_config(
    page_title="Dashboard | LearnMate",
    layout="wide",
    initial_sidebar_state="expanded",
)

config = load_config()
logger = get_logger("learnmate.app", level=config.log_level)


def render_agent_architecture() -> None:
    """Display the multi-agent LearnMate learning workflow."""
    st.subheader("Agentic Learning Pathway Architecture")
    cols = st.columns(5)
    agents = [
        ("1. Intake & Profile", "Captures goals, interests, study hours, and language preference."),
        ("2. Adaptive Assessment", "Runs non-repeating adaptive questions and confidence estimates."),
        ("3. Skill Gap & Readiness", "Evaluates topic gaps against target career requirements."),
        ("4. Planner, Recovery & Revision", "Builds prerequisite roadmaps, recovery plans, and spaced reviews."),
        ("5. Explainer, Projects & Orchestrate", "Delivers EN/TA Granite rationales, projects, and workflow logs."),
    ]
    for col, (title, summary) in zip(cols, agents):
        with col:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.caption(summary)


def render_learner_overview(db: DatabaseManager, student_id: int, primary_domain: str) -> None:
    """Display personalized learner progress, motivation badges, and next recommended action."""
    motivation = MotivationService(db).get_motivation_overview(student_id)
    analytics = AnalyticsService(db).get_detailed_analytics(student_id)
    orchestrator = OrchestrationStateMachine(db)
    orch_status = orchestrator.evaluate_state(student_id=student_id, domain_id=primary_domain)
    revision_summary = RevisionAgent(db).get_retention_summary(student_id=student_id)
    recovery_check = RoadmapRecoveryAgent(db).detect_recovery_needs(
        student_id=student_id, domain_id=primary_domain
    )

    st.info(motivation.positive_notification)

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Completed Modules", analytics.summary.completed_modules)
    m2.metric("Hours Logged", f"{analytics.summary.total_hours_logged:.1f}h")
    m3.metric("Study Streak", f"{motivation.study_streak_days} day(s)")
    m4.metric("Due Revisions", revision_summary.due_now_count)
    m5.metric("Projects Shipped", analytics.completed_projects)

    left, right = st.columns([2, 1])
    with left:
        with st.container(border=True):
            st.markdown(f"**Current Workflow State:** `{orch_status.current_state.value}`")
            st.write(f"**Next Suggested Agent Action:** {orch_status.next_agent}")
            st.caption(f"Orchestration Mode: {orch_status.orchestrate_mode}")
            if recovery_check.needs_recovery:
                st.warning(recovery_check.supportive_message)
            st.caption(motivation.weekly_summary_message)
    with right:
        with st.container(border=True):
            st.markdown("**Earned Milestone Badges**")
            if not motivation.earned_badges:
                st.caption("Complete your first assessment or module to unlock badges.")
            else:
                for badge in motivation.earned_badges[:4]:
                    st.markdown(f"- **{badge['badge_title']}** — {badge['description']}")


def render_domain_cards() -> None:
    """Render currently active learning domains from the expandable registry."""
    st.subheader("Supported Learning Domains")
    domains = list_domains(active_only=True)
    cols = st.columns(len(domains) if domains else 1)

    for col, domain in zip(cols, domains):
        with col:
            with st.container(border=True):
                st.markdown(f"### {domain.display_name}")
                st.write(domain.description)
                st.markdown("**Core Skill Areas:**")
                for topic in domain.core_topics:
                    st.markdown(f"- {topic}")


def render_database_summary(db: DatabaseManager) -> None:
    """Render verified SQLite readiness and IBM watsonx integration mode."""
    st.subheader("Platform Readiness & Services")
    table_counts = db.get_table_counts()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("SQLite Tables", len(table_counts))
    c2.metric("Catalog Courses", table_counts.get("courses", 0))
    c3.metric("Learning Projects", table_counts.get("learning_projects", 0))
    c4.metric(
        "IBM Granite Status",
        "Connected" if config.has_ibm_credentials else "Offline Fallback Ready",
    )


def main() -> None:
    """Render the LearnMate Dashboard."""
    try:
        db = get_db_manager()
        if not db.health_check():
            st.error("SQLite database health check failed. Please review application logs.")
            logger.error("SQLite health check returned False.")
            return
    except (DatabaseError, CatalogValidationError, FileNotFoundError) as exc:
        st.error(f"Unable to initialize the local database or course catalog: {exc}")
        logger.exception("Startup failure in Streamlit app.")
        return

    student = render_sidebar_session(db)

    st.title("LearnMate – Agentic Course Pathway Coach")
    st.write(
        "An intelligent learning coach that assesses your current skills, analyzes career readiness, "
        "builds prerequisite-validated weekly roadmaps, schedules spaced revisions, recommends projects, "
        "and adapts supportively as your schedule evolves."
    )

    if student is not None:
        st.success(
            f"Signed in as {student.full_name} | Career Goal: {student.career_goal} | "
            f"Weekly Budget: {student.weekly_study_hours:.1f} hrs/week"
        )
        primary_domain = student.interests[0] if student.interests else "frontend_development"
        render_learner_overview(db, student.id, primary_domain)
    else:
        st.info("Open 'My Learning Profile' in the sidebar to sign in or create your learner account.")

    st.divider()
    render_agent_architecture()
    st.divider()
    render_domain_cards()
    st.divider()
    render_database_summary(db)


if __name__ == "__main__":
    main()
