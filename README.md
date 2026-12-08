# LearnMate – Agentic Course Pathway Coach

**IBM SkillsBuild / AICTE Problem Statement 12: Agentic AI for Personalized Course Pathways**

LearnMate is an intelligent, learner-first multi-agent platform built with **Python, Streamlit, Plotly, SQLite, IBM watsonx.ai (IBM Granite), IBM IAM, Requests, and IBM watsonx Orchestrate**. It evaluates student skills adaptively without repeating questions unnecessarily, builds a Skill Gap Radar and evidence-backed Career Readiness analysis, schedules prerequisite-validated roadmaps with 5-part bilingual explanations (English and Tamil), detects missed milestones to propose non-blaming recovery plans, schedules spaced revisions, recommends progressive mini-projects, simulates What-If schedules, and provides rich interactive analytics.

---

## Strict Technology Stack

1. **IBM watsonx Orchestrate** – Multi-agent coordination, retry/deduplication, audit logging, and OpenAPI 3.0 contract (`services/orchestrate_coordinator.py`)
2. **IBM Bob** – AI-assisted development tool (design/build workflow only)
3. **Python** – Backend business logic, agent state machine, DAG engine, simulator, and test suite
4. **IBM watsonx.ai with IBM Granite** – Bilingual (English & Tamil) explanations and pathway summaries (`services/watsonx_granite.py`)
5. **Streamlit & Plotly** – 11 interactive views (`app.py`, `pages/`)
6. **IBM IAM** – Secure API-key-to-Bearer token exchange (`services/ibm_iam.py`)
7. **Requests** – HTTP communication with IBM IAM, watsonx.ai, watsonx Orchestrate, and SSRF-safe catalog URL checks
8. **SQLite** – Persistent database with non-destructive schema migrations (`database/schema.sql`, `database/migrations.py`, `database/db_manager.py`)
9. **CSV / JSON** – Course catalog (`data/courses.csv`), question bank (`data/assessments.json`), career role benchmarks (`data/career_requirements.json`), and mini-projects (`data/projects.json`)
10. **Git & GitHub** – Version control

---

## Multi-Agent & Core Architecture

| Component | Module | Responsibility |
| --- | --- | --- |
| **Intake Agent** | `agents/intake_agent.py` | Captures goals, interests, weekly hours, experience, format, and language (`en` / `ta`). |
| **Learner Auth** | `core/auth.py` | PBKDF2-HMAC-SHA256 authentication, legacy profile activation, and per-learner data isolation. |
| **Assessment Agent** | `agents/assessment_agent.py` | Anti-repeat 6-question adaptive evaluation, topic confidence scores, and transparent diagnostics. |
| **Skill Gap Agent** | `agents/skill_gap_agent.py` | Compares assessed & overridden skills against target career requirements for the Skill Gap Radar. |
| **Career Readiness Agent** | `agents/career_readiness_agent.py` | Calculates weighted role readiness backed by assessment, course, and project evidence. |
| **Prerequisite Engine** | `core/prerequisite_engine.py` | Validates DAG integrity, detects cycles, and topologically orders prerequisites. |
| **Planner Agent** | `agents/planner_agent.py` | Schedules prerequisite-validated weekly roadmaps with due dates, unlocks, and postponed course notes. |
| **Recovery Agent** | `agents/recovery_agent.py` | Detects missed deadlines or stalled modules and creates non-blaming accept/reject recovery proposals. |
| **Coach Agent** | `agents/coach_agent.py` | Collects module progress and difficulty/pace feedback, triggering adaptive replanning. |
| **Revision Agent** | `agents/revision_agent.py` | Runs spaced-repetition intervals (3d/7d/14d/30d), mini-quizzes, and pre/post retention tracking. |
| **Project Agent** | `agents/project_agent.py` | Recommends starter, intermediate, and capstone projects mapped to skills and prerequisites. |
| **Explainer Agent** | `agents/explainer_agent.py` | Generates 5-part EN/TA course rationales via IBM Granite with clearly labelled offline fallback. |
| **What-If Simulator** | `core/simulator.py` | Non-mutating side-by-side comparison of weekly hour commitments, revision time, and project unlocks. |
| **Motivation & Analytics** | `core/motivation.py`, `core/analytics.py` | Non-punitive streaks, milestone badges, trend charts, and orchestration logs. |
| **Catalog Intelligence** | `core/catalog_loader.py` | CSV/JSON import-export, cycle/orphan/duplicate checks, and SSRF-safe URL reachability audit. |

---

## Setup & Installation

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# Optional: configure IBM_CLOUD_API_KEY, WATSONX_PROJECT_ID, and WATSONX_ORCHESTRATE_* in .env
```

---

## Running the Application (11 Views)

```bash
streamlit run app.py
```

1. **Dashboard (`app.py`)** – Learner summary, streaks, badges, workflow state, and platform health.
2. **My Learning Profile (`pages/1_My_Learning_Profile.py`)** – Sign in/registration, profile editor, and domain directory.
3. **Skill Assessment (`pages/2_Skill_Assessment.py`)** – Adaptive 6-question assessment with anti-repeat logic and diagnostics.
4. **Skill Gap Analysis (`pages/3_Skill_Gap_Analysis.py`)** – Plotly Skill Gap Radar and prioritized next steps.
5. **Career Readiness (`pages/4_Career_Readiness.py`)** – Weighted readiness analysis with supporting evidence and remaining skills.
6. **Personalized Roadmap (`pages/5_Personalized_Roadmap.py`)** – Weekly pathway, 5-part explainable rationales, recovery accept/reject, and feedback.
7. **Revision Center (`pages/6_Revision_Center.py`)** – Spaced repetition schedule, mini-quizzes, and retention charts.
8. **Project Recommendations (`pages/7_Project_Recommendations.py`)** – Progressive starter-to-capstone mini-projects.
9. **What-If Simulator (`pages/8_What_If_Simulator.py`)** – Non-mutating commitment comparator.
10. **Learning Analytics (`pages/9_Learning_Analytics.py`)** – Interactive Plotly charts, trends, and orchestration audit logs.
11. **Feedback and Settings (`pages/10_Feedback_and_Settings.py`)** – AI Coach, manual skill overrides, recommendation ratings, catalog tools, and IBM config.

---

## Verification & Testing

```bash
python3 -m py_compile app.py core/*.py database/*.py agents/*.py services/*.py pages/*.py tests/*.py
python3 -m unittest discover -s tests -v
```
