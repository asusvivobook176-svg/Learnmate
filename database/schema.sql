-- LearnMate SQLite Database Schema
-- Enables foreign key integrity across all tables.
PRAGMA foreign_keys = ON;

-- 1. Student Profiles (with local authentication & streak metadata)
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL DEFAULT '',
    interests_json TEXT NOT NULL DEFAULT '[]',
    career_goal TEXT NOT NULL DEFAULT '',
    experience_level TEXT NOT NULL DEFAULT 'beginner'
        CHECK (experience_level IN ('beginner', 'intermediate', 'advanced')),
    weekly_study_hours REAL NOT NULL DEFAULT 6.0
        CHECK (weekly_study_hours > 0 AND weekly_study_hours <= 168),
    learning_preference TEXT NOT NULL DEFAULT 'balanced'
        CHECK (learning_preference IN ('hands_on', 'video', 'reading', 'balanced')),
    preferred_language TEXT NOT NULL DEFAULT 'en'
        CHECK (preferred_language IN ('en', 'ta')),
    study_streak_days INTEGER NOT NULL DEFAULT 0,
    last_study_date TEXT,
    last_login_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2. Assessment Sessions & Adaptive Question Responses
CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    domain_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'in_progress'
        CHECK (status IN ('in_progress', 'completed')),
    overall_score REAL,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT,
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS assessment_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER NOT NULL,
    question_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    difficulty TEXT NOT NULL
        CHECK (difficulty IN ('beginner', 'intermediate', 'advanced')),
    selected_option TEXT NOT NULL,
    is_correct INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
    answered_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);

-- 3. Topic-Wise Skill Levels, Overrides & Skill Gap Analysis
CREATE TABLE IF NOT EXISTS student_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    domain_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    estimated_level TEXT NOT NULL
        CHECK (estimated_level IN ('novice', 'beginner', 'intermediate', 'advanced')),
    proficiency_score REAL NOT NULL DEFAULT 0.0
        CHECK (proficiency_score >= 0.0 AND proficiency_score <= 100.0),
    has_skill_gap INTEGER NOT NULL DEFAULT 1 CHECK (has_skill_gap IN (0, 1)),
    manual_override_level TEXT,
    override_reason TEXT NOT NULL DEFAULT '',
    confidence_score REAL NOT NULL DEFAULT 0.0,
    assessed_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (student_id, domain_id, topic),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

-- 4. Course Catalog
CREATE TABLE IF NOT EXISTS courses (
    course_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    difficulty TEXT NOT NULL
        CHECK (difficulty IN ('beginner', 'intermediate', 'advanced')),
    duration_hours REAL NOT NULL CHECK (duration_hours > 0),
    prerequisites_json TEXT NOT NULL DEFAULT '[]',
    provider TEXT NOT NULL,
    source_url TEXT NOT NULL,
    learning_format TEXT NOT NULL DEFAULT 'mixed',
    description TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 5. Personalized Roadmaps & Ordered Pathway Items
CREATE TABLE IF NOT EXISTS roadmaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    domain_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'superseded', 'completed')),
    total_hours REAL NOT NULL DEFAULT 0.0,
    estimated_weeks INTEGER NOT NULL DEFAULT 1,
    summary_explanation TEXT NOT NULL DEFAULT '',
    target_completion_date TEXT,
    acceptance_status TEXT NOT NULL DEFAULT 'accepted'
        CHECK (acceptance_status IN ('proposed', 'accepted', 'rejected')),
    proposal_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS roadmap_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    roadmap_id INTEGER NOT NULL,
    course_id TEXT NOT NULL,
    sequence_order INTEGER NOT NULL,
    scheduled_week INTEGER NOT NULL DEFAULT 1,
    due_date TEXT,
    rationale_en TEXT NOT NULL DEFAULT '',
    rationale_ta TEXT NOT NULL DEFAULT '',
    satisfies_prereqs_for_json TEXT NOT NULL DEFAULT '[]',
    postponed_reason TEXT NOT NULL DEFAULT '',
    is_locked_completed INTEGER NOT NULL DEFAULT 0 CHECK (is_locked_completed IN (0, 1)),
    FOREIGN KEY (roadmap_id) REFERENCES roadmaps(id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT
);

-- 6. Module Completion Tracking
CREATE TABLE IF NOT EXISTS module_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    course_id TEXT NOT NULL,
    roadmap_id INTEGER,
    status TEXT NOT NULL DEFAULT 'not_started'
        CHECK (status IN ('not_started', 'in_progress', 'completed', 'needs_review')),
    completion_percent REAL NOT NULL DEFAULT 0.0
        CHECK (completion_percent >= 0.0 AND completion_percent <= 100.0),
    hours_spent REAL NOT NULL DEFAULT 0.0 CHECK (hours_spent >= 0.0),
    completed_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (student_id, course_id),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT,
    FOREIGN KEY (roadmap_id) REFERENCES roadmaps(id) ON DELETE SET NULL
);

-- 7. Student Feedback & Difficulty Signals
CREATE TABLE IF NOT EXISTS student_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    course_id TEXT NOT NULL,
    roadmap_id INTEGER,
    difficulty_rating INTEGER NOT NULL CHECK (difficulty_rating BETWEEN 1 AND 5),
    pace_feedback TEXT NOT NULL DEFAULT 'just_right'
        CHECK (pace_feedback IN ('too_slow', 'just_right', 'too_fast')),
    needs_help INTEGER NOT NULL DEFAULT 0 CHECK (needs_help IN (0, 1)),
    comments TEXT NOT NULL DEFAULT '',
    submitted_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT,
    FOREIGN KEY (roadmap_id) REFERENCES roadmaps(id) ON DELETE SET NULL
);

-- 8. Dynamic Replanning History
CREATE TABLE IF NOT EXISTS replanning_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    previous_roadmap_id INTEGER,
    new_roadmap_id INTEGER NOT NULL,
    trigger_reason TEXT NOT NULL,
    preserved_course_ids_json TEXT NOT NULL DEFAULT '[]',
    explanation_en TEXT NOT NULL DEFAULT '',
    explanation_ta TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (previous_roadmap_id) REFERENCES roadmaps(id) ON DELETE SET NULL,
    FOREIGN KEY (new_roadmap_id) REFERENCES roadmaps(id) ON DELETE CASCADE
);

-- 9. Career Requirements Matrix (Phase 2/3)
CREATE TABLE IF NOT EXISTS career_requirements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id TEXT NOT NULL,
    role_title TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    required_level TEXT NOT NULL
        CHECK (required_level IN ('beginner', 'intermediate', 'advanced')),
    minimum_score REAL NOT NULL DEFAULT 70.0
        CHECK (minimum_score >= 0.0 AND minimum_score <= 100.0),
    importance_weight REAL NOT NULL DEFAULT 1.0,
    description TEXT NOT NULL DEFAULT '',
    UNIQUE (role_id, topic)
);

-- 10. Knowledge Retention & Revision Schedule (Phase 2/4)
CREATE TABLE IF NOT EXISTS revision_schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    domain_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    interval_stage INTEGER NOT NULL DEFAULT 1,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'completed', 'skipped')),
    pre_revision_score REAL NOT NULL DEFAULT 0.0,
    post_revision_score REAL,
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

-- 11. Project-Based Learning Catalog & Progress (Phase 2/4)
CREATE TABLE IF NOT EXISTS learning_projects (
    project_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    complexity_level TEXT NOT NULL
        CHECK (complexity_level IN ('starter', 'intermediate', 'capstone')),
    target_skills_json TEXT NOT NULL DEFAULT '[]',
    prerequisite_courses_json TEXT NOT NULL DEFAULT '[]',
    estimated_hours REAL NOT NULL DEFAULT 4.0,
    objectives_json TEXT NOT NULL DEFAULT '[]',
    expected_outcomes_json TEXT NOT NULL DEFAULT '[]',
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS project_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    project_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'recommended'
        CHECK (status IN ('recommended', 'in_progress', 'completed')),
    submission_notes TEXT NOT NULL DEFAULT '',
    completed_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (student_id, project_id),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (project_id) REFERENCES learning_projects(project_id) ON DELETE CASCADE
);

-- 12. Human Recommendation Feedback (Phase 2/5)
CREATE TABLE IF NOT EXISTS recommendation_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    course_id TEXT NOT NULL,
    roadmap_id INTEGER,
    rating TEXT NOT NULL CHECK (rating IN ('helpful', 'not_relevant', 'needs_adjustment')),
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (roadmap_id) REFERENCES roadmaps(id) ON DELETE SET NULL
);

-- 13. Learning Motivation Milestones & Badges (Phase 2/5)
CREATE TABLE IF NOT EXISTS learning_milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    milestone_key TEXT NOT NULL,
    badge_title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    earned_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (student_id, milestone_key),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

-- 14. Agent Execution Logs (Deduplication, Retries, & Orchestration Audit)
CREATE TABLE IF NOT EXISTS agent_execution_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER,
    agent_name TEXT NOT NULL,
    workflow_state TEXT NOT NULL,
    execution_mode TEXT NOT NULL
        CHECK (execution_mode IN ('watsonx_orchestrate', 'local_state_machine')),
    request_fingerprint TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed', 'deduplicated')),
    retry_count INTEGER NOT NULL DEFAULT 0,
    duration_ms REAL NOT NULL DEFAULT 0.0,
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_assessments_student ON assessments(student_id);
CREATE INDEX IF NOT EXISTS idx_student_skills_student ON student_skills(student_id);
CREATE INDEX IF NOT EXISTS idx_courses_domain ON courses(domain_id);
CREATE INDEX IF NOT EXISTS idx_roadmaps_student ON roadmaps(student_id);
CREATE INDEX IF NOT EXISTS idx_module_progress_student ON module_progress(student_id);
CREATE INDEX IF NOT EXISTS idx_feedback_student ON student_feedback(student_id);
CREATE INDEX IF NOT EXISTS idx_replan_student ON replanning_history(student_id);
CREATE INDEX IF NOT EXISTS idx_career_req_role ON career_requirements(role_id);
CREATE INDEX IF NOT EXISTS idx_revision_student ON revision_schedule(student_id);
CREATE INDEX IF NOT EXISTS idx_project_progress_student ON project_progress(student_id);
CREATE INDEX IF NOT EXISTS idx_rec_feedback_student ON recommendation_feedback(student_id);
CREATE INDEX IF NOT EXISTS idx_milestones_student ON learning_milestones(student_id);
CREATE INDEX IF NOT EXISTS idx_agent_logs_student ON agent_execution_logs(student_id, request_fingerprint);
