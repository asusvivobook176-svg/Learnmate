"""Knowledge Retention & Spaced Revision System for LearnMate."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional

from agents.assessment_agent import AssessmentAgent, AssessmentQuestion
from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

# Spaced repetition interval schedule in days across mastery stages 1..4
REVISION_INTERVAL_DAYS: Dict[int, int] = {
    1: 3,
    2: 7,
    3: 14,
    4: 30,
}


@dataclass(frozen=True)
class RevisionResult:
    """Outcome of grading a spaced-repetition mini-assessment."""

    revision_id: int
    topic: str
    pre_score: float
    post_score: float
    score_delta: float
    correct_count: int
    total_questions: int
    next_due_date: Optional[str]
    feedback_message: str


@dataclass(frozen=True)
class RetentionSummary:
    """Aggregated retention analytics and scheduled revisions for a learner."""

    pending_count: int
    due_now_count: int
    completed_count: int
    average_retention_gain: float
    topics_needing_reinforcement: tuple[str, ...]
    pending_items: tuple[Dict[str, object], ...]
    completed_items: tuple[Dict[str, object], ...]


class RevisionAgent:
    """Schedules spaced revision activities, serves mini-quizzes, and tracks improvement."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.assessment_agent = AssessmentAgent(db)

    def sync_revision_schedule(
        self,
        student_id: int,
        domain_id: str,
        reference_date: Optional[date] = None,
    ) -> int:
        """Create missing spaced-repetition items from assessed skills and completed modules."""
        ref = reference_date or date.today()
        skills = self.db.get_student_skills(student_id=student_id, domain_id=domain_id)
        existing_pending = {
            str(r["topic"])
            for r in self.db.list_revision_schedule(
                student_id=student_id, domain_id=domain_id, status="pending"
            )
        }
        completed_courses = {
            str(p["topic"]): p
            for p in self.db.get_student_progress(student_id)
            if str(p["domain_id"]) == domain_id and str(p["status"]) in ("completed", "needs_review")
        }

        created = 0
        seen_topics = set()
        for skill in skills:
            topic = str(skill["topic"])
            seen_topics.add(topic)
            if topic in existing_pending:
                continue
            score = float(skill["proficiency_score"])
            has_gap = bool(int(skill["has_skill_gap"]))
            prog = completed_courses.get(topic)

            if has_gap or (prog and prog["status"] == "needs_review"):
                # Needs reinforcement promptly
                due_dt = ref.isoformat()
                stage = 1
            else:
                due_dt = (ref + timedelta(days=REVISION_INTERVAL_DAYS[1])).isoformat()
                stage = 1

            self.db.create_revision_item(
                student_id=student_id,
                domain_id=domain_id,
                topic=topic,
                interval_stage=stage,
                due_date=due_dt,
                pre_revision_score=score,
            )
            created += 1

        # Also schedule revisions for completed/review topics even if no assessment skill row existed yet
        for topic, prog in completed_courses.items():
            if topic in seen_topics or topic in existing_pending:
                continue
            due_dt = (
                ref.isoformat()
                if prog["status"] == "needs_review"
                else (ref + timedelta(days=REVISION_INTERVAL_DAYS[1])).isoformat()
            )
            self.db.create_revision_item(
                student_id=student_id,
                domain_id=domain_id,
                topic=topic,
                interval_stage=1,
                due_date=due_dt,
                pre_revision_score=50.0 if prog["status"] == "needs_review" else 75.0,
            )
            created += 1

        return created

    def build_revision_quiz(
        self,
        domain_id: str,
        topic: str,
        num_questions: int = 2,
    ) -> List[AssessmentQuestion]:
        """Generate a short topic-specific revision assessment from assessments.json."""
        domain_questions = self.assessment_agent._questions_by_domain.get(domain_id, [])
        topic_questions = [q for q in domain_questions if q.topic == topic]
        if not topic_questions:
            # Fallback to domain questions if custom topic added without bank entry
            domain = get_domain(domain_id)
            if domain and domain_questions:
                topic_questions = domain_questions
        return topic_questions[: max(1, int(num_questions))]

    def submit_revision_quiz(
        self,
        student_id: int,
        revision_id: int,
        questions: List[AssessmentQuestion],
        selected_answers: Dict[str, str],
        reference_date: Optional[date] = None,
    ) -> RevisionResult:
        """Grade a short revision quiz, track delta, and schedule the next spaced interval."""
        rows = self.db.list_revision_schedule(student_id=student_id)
        rev_row = next((r for r in rows if int(r["id"]) == int(revision_id)), None)
        if rev_row is None:
            raise ValueError(f"Revision item id={revision_id} not found for student_id={student_id}.")

        if not questions:
            raise ValueError("Cannot grade an empty revision quiz.")

        correct_count = 0
        for q in questions:
            chosen = selected_answers.get(q.question_id, "")
            if chosen == q.correct_option:
                correct_count += 1

        post_score = round((correct_count / len(questions)) * 100.0, 1)
        pre_score = float(rev_row["pre_revision_score"])
        delta = round(post_score - pre_score, 1)
        domain_id = str(rev_row["domain_id"])
        topic = str(rev_row["topic"])
        current_stage = int(rev_row["interval_stage"])
        ref = reference_date or date.today()

        self.db.complete_revision_item(
            revision_id=revision_id,
            post_revision_score=post_score,
            status="completed",
        )

        # Update topic skill score upward when revision proves improved retention
        existing_skills = {
            str(s["topic"]): s for s in self.db.get_student_skills(student_id, domain_id)
        }
        prev_skill = existing_skills.get(topic)
        prev_prof = float(prev_skill["proficiency_score"]) if prev_skill else pre_score
        if post_score > prev_prof:
            new_level = (
                "advanced" if post_score >= 85 else ("intermediate" if post_score >= 70 else "beginner")
            )
            self.db.upsert_student_skill(
                student_id=student_id,
                domain_id=domain_id,
                topic=topic,
                estimated_level=new_level,
                proficiency_score=post_score,
                has_skill_gap=post_score < 70.0,
                confidence_score=max(70.0, post_score),
            )

        # Schedule next spaced interval
        if post_score >= 70.0:
            next_stage = min(4, current_stage + 1)
            next_days = REVISION_INTERVAL_DAYS[next_stage]
            next_due = (ref + timedelta(days=next_days)).isoformat()
            feedback = (
                f"Strong retention on {topic} ({post_score:.0f}%). "
                f"Next spaced review scheduled in {next_days} day(s) ({next_due})."
            )
        else:
            next_stage = 1
            next_due = (ref + timedelta(days=2)).isoformat()
            feedback = (
                f"Good practice check on {topic} ({post_score:.0f}%). "
                f"We scheduled a short follow-up reinforcement check in 2 days ({next_due})."
            )

        self.db.create_revision_item(
            student_id=student_id,
            domain_id=domain_id,
            topic=topic,
            interval_stage=next_stage,
            due_date=next_due,
            pre_revision_score=post_score,
        )

        logger.info(
            "Completed revision id=%d student_id=%d topic=%s pre=%.1f post=%.1f",
            revision_id,
            student_id,
            topic,
            pre_score,
            post_score,
        )

        return RevisionResult(
            revision_id=revision_id,
            topic=topic,
            pre_score=pre_score,
            post_score=post_score,
            score_delta=delta,
            correct_count=correct_count,
            total_questions=len(questions),
            next_due_date=next_due,
            feedback_message=feedback,
        )

    def get_retention_summary(
        self,
        student_id: int,
        domain_id: Optional[str] = None,
        reference_date: Optional[date] = None,
    ) -> RetentionSummary:
        """Compute pending/due counts, retention score improvements, and reinforcement topics."""
        today_str = (reference_date or date.today()).isoformat()
        pending = self.db.list_revision_schedule(
            student_id=student_id, domain_id=domain_id, status="pending"
        )
        completed = self.db.list_revision_schedule(
            student_id=student_id, domain_id=domain_id, status="completed"
        )

        due_now = [r for r in pending if str(r["due_date"]) <= today_str]
        deltas = [
            float(r["post_revision_score"]) - float(r["pre_revision_score"])
            for r in completed
            if r.get("post_revision_score") is not None
        ]
        avg_gain = round(sum(deltas) / len(deltas), 1) if deltas else 0.0

        reinforce_topics = tuple(
            dict.fromkeys(
                str(r["topic"])
                for r in pending
                if float(r["pre_revision_score"]) < 70.0 or str(r["due_date"]) <= today_str
            )
        )

        return RetentionSummary(
            pending_count=len(pending),
            due_now_count=len(due_now),
            completed_count=len(completed),
            average_retention_gain=avg_gain,
            topics_needing_reinforcement=reinforce_topics,
            pending_items=tuple(pending),
            completed_items=tuple(completed),
        )
