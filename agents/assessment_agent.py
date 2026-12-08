"""Adaptive Assessment Agent for evaluating topic-wise skills, confidence, and anti-repeat selection."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from core.config import load_config
from core.domains import get_domain
from core.logger import get_logger
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

DIFFICULTY_ORDER = ("beginner", "intermediate", "advanced")
DIFFICULTY_WEIGHTS: Dict[str, float] = {
    "beginner": 60.0,
    "intermediate": 80.0,
    "advanced": 100.0,
}
QUESTIONS_PER_ASSESSMENT = 6
SKILL_GAP_THRESHOLD = 70.0


@dataclass(frozen=True)
class AssessmentQuestion:
    """Single multiple-choice adaptive question from assessments.json."""

    question_id: str
    domain_id: str
    topic: str
    difficulty: str
    prompt: str
    options: tuple[str, ...]
    correct_option: str
    explanation: str


@dataclass(frozen=True)
class TopicSkillEstimate:
    """Evaluated skill estimate, confidence, and gap indicator for a single topic."""

    topic: str
    estimated_level: str
    proficiency_score: float
    has_skill_gap: bool
    question_difficulty: str
    answered_correctly: bool
    confidence_score: float = 0.0


@dataclass(frozen=True)
class AssessmentDiagnosticSummary:
    """Transparent summary explaining adaptive progression, weak topics, and confidence."""

    assessment_id: int
    domain_id: str
    overall_score: float
    difficulty_progression: tuple[str, ...]
    strong_topics: tuple[str, ...]
    weak_topics: tuple[str, ...]
    average_confidence: float
    unseen_questions_used: int
    narrative_summary: str


@dataclass(frozen=True)
class AssessmentSummary:
    """Completed assessment summary including score and topic-wise skill gaps."""

    assessment_id: int
    student_id: int
    domain_id: str
    overall_score: float
    total_questions: int
    correct_count: int
    topic_estimates: tuple[TopicSkillEstimate, ...]
    diagnostic: Optional[AssessmentDiagnosticSummary] = None


class AssessmentBankError(Exception):
    """Raised when the adaptive assessment question bank is missing or malformed."""


class AssessmentAgent:
    """Conducts 6 adaptive questions per domain, avoids unnecessary repeats, and computes skill estimates."""

    def __init__(
        self, db: DatabaseManager, question_bank_path: Optional[Path] = None
    ) -> None:
        self.db = db
        config = load_config()
        self.question_bank_path = (
            Path(question_bank_path)
            if question_bank_path is not None
            else config.data_dir / "assessments.json"
        )
        self._questions_by_domain = self._load_question_bank()

    def _load_question_bank(self) -> Dict[str, List[AssessmentQuestion]]:
        if not self.question_bank_path.exists():
            raise FileNotFoundError(
                f"Assessment question bank not found: {self.question_bank_path}"
            )

        try:
            raw_data = json.loads(self.question_bank_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise AssessmentBankError(f"Invalid JSON in assessment bank: {exc}") from exc

        if not isinstance(raw_data, dict):
            raise AssessmentBankError("Assessment bank root must be a JSON object.")

        bank: Dict[str, List[AssessmentQuestion]] = {}
        for domain_id, items in raw_data.items():
            if not isinstance(items, list):
                raise AssessmentBankError(f"Domain '{domain_id}' questions must be a list.")

            parsed_items: List[AssessmentQuestion] = []
            for item in items:
                difficulty = str(item.get("difficulty", "")).strip().lower()
                if difficulty not in DIFFICULTY_ORDER:
                    raise AssessmentBankError(
                        f"Invalid question difficulty '{difficulty}' in {domain_id}."
                    )
                options = tuple(str(opt) for opt in item.get("options", []))
                correct_option = str(item.get("correct_option", ""))
                if len(options) < 2 or correct_option not in options:
                    raise AssessmentBankError(
                        f"Question '{item.get('question_id')}' has invalid options or correct_option."
                    )

                parsed_items.append(
                    AssessmentQuestion(
                        question_id=str(item["question_id"]),
                        domain_id=domain_id,
                        topic=str(item["topic"]),
                        difficulty=difficulty,
                        prompt=str(item["prompt"]),
                        options=options,
                        correct_option=correct_option,
                        explanation=str(item.get("explanation", "")),
                    )
                )
            bank[domain_id] = parsed_items

        return bank

    def start_assessment(self, student_id: int, domain_id: str) -> int:
        """Create a new assessment session in SQLite for a student and domain."""
        domain = get_domain(domain_id)
        if domain is None or not domain.is_active:
            raise ValueError(f"Unknown or inactive domain '{domain_id}'.")
        if domain_id not in self._questions_by_domain:
            raise AssessmentBankError(f"No assessment questions available for '{domain_id}'.")

        assessment_id = self.db.create_assessment(student_id=student_id, domain_id=domain_id)
        logger.info(
            "Started assessment id=%d for student_id=%d domain=%s",
            assessment_id,
            student_id,
            domain_id,
        )
        return assessment_id

    def _compute_next_difficulty(
        self, initial_level: str, prior_answers: List[Dict[str, object]]
    ) -> str:
        """Adapt difficulty upward after a correct answer and downward after an incorrect answer."""
        if not prior_answers:
            return initial_level if initial_level in DIFFICULTY_ORDER else "beginner"

        last_answer = prior_answers[-1]
        last_diff = str(last_answer.get("difficulty", "beginner"))
        idx = DIFFICULTY_ORDER.index(last_diff) if last_diff in DIFFICULTY_ORDER else 0
        was_correct = bool(int(last_answer.get("is_correct", 0)))

        if was_correct:
            return DIFFICULTY_ORDER[min(idx + 1, len(DIFFICULTY_ORDER) - 1)]
        return DIFFICULTY_ORDER[max(idx - 1, 0)]

    def get_next_question(
        self, assessment_id: int, starting_experience: str = "beginner"
    ) -> Optional[AssessmentQuestion]:
        """Select the next adaptive question covering the next unassessed topic while avoiding repeats."""
        assessment = self.db.get_assessment(assessment_id)
        if assessment is None:
            raise ValueError(f"Assessment id={assessment_id} not found.")
        if assessment["status"] == "completed":
            return None

        student_id = int(assessment["student_id"])
        domain_id = str(assessment["domain_id"])
        domain = get_domain(domain_id)
        if domain is None:
            raise ValueError(f"Domain '{domain_id}' is not registered.")

        prior_answers = self.db.list_assessment_answers(assessment_id)
        if len(prior_answers) >= QUESTIONS_PER_ASSESSMENT:
            return None

        answered_topics = {str(ans["topic"]) for ans in prior_answers}
        answered_q_ids = {str(ans["question_id"]) for ans in prior_answers}

        # Historical question_ids previously answered by this student to avoid unnecessary repeats
        historical_q_ids: Set[str] = set(
            self.db.list_previously_asked_question_ids(student_id=student_id, domain_id=domain_id)
        ) - answered_q_ids

        # Order weak existing topics slightly earlier on retakes while covering all 6 core topics
        existing_skills = {
            str(s["topic"]): float(s["proficiency_score"])
            for s in self.db.get_student_skills(student_id=student_id, domain_id=domain_id)
        }
        remaining_topics = [t for t in domain.core_topics if t not in answered_topics]
        if not remaining_topics:
            return None
        if existing_skills and not prior_answers:
            # Start retakes on the weakest topic if historical skill gaps exist
            remaining_topics.sort(key=lambda t: existing_skills.get(t, 0.0))

        target_topic = remaining_topics[0]
        target_difficulty = self._compute_next_difficulty(starting_experience, prior_answers)
        domain_questions = self._questions_by_domain.get(domain_id, [])
        topic_candidates = [
            q for q in domain_questions
            if q.topic == target_topic and q.question_id not in answered_q_ids
        ]

        # Priority 1: exact topic + adapted difficulty + unseen across prior retakes
        for q in topic_candidates:
            if q.difficulty == target_difficulty and q.question_id not in historical_q_ids:
                return q

        # Priority 2: exact topic + unseen across prior retakes (adjacent difficulty preferred)
        target_idx = DIFFICULTY_ORDER.index(target_difficulty)
        unseen_candidates = [q for q in topic_candidates if q.question_id not in historical_q_ids]
        if unseen_candidates:
            unseen_candidates.sort(
                key=lambda q: abs(DIFFICULTY_ORDER.index(q.difficulty) - target_idx)
            )
            return unseen_candidates[0]

        # Priority 3: exact topic + adapted difficulty (if all difficulties in topic were seen previously)
        for q in topic_candidates:
            if q.difficulty == target_difficulty:
                return q

        # Priority 4: any remaining question in the topic
        if topic_candidates:
            return topic_candidates[0]

        raise AssessmentBankError(
            f"No remaining questions found for domain '{domain_id}', topic '{target_topic}'."
        )

    def submit_answer(
        self,
        assessment_id: int,
        question: AssessmentQuestion,
        selected_option: str,
    ) -> Tuple[bool, Optional[AssessmentSummary]]:
        """Evaluate and persist an answer; finalize assessment automatically after 6 questions."""
        if selected_option not in question.options:
            raise ValueError("Selected option does not belong to this question.")

        assessment = self.db.get_assessment(assessment_id)
        if assessment is None:
            raise ValueError(f"Assessment id={assessment_id} not found.")
        if assessment["status"] == "completed":
            raise ValueError(f"Assessment id={assessment_id} is already completed.")

        is_correct = selected_option == question.correct_option
        self.db.save_assessment_answer(
            assessment_id=assessment_id,
            question_id=question.question_id,
            topic=question.topic,
            difficulty=question.difficulty,
            selected_option=selected_option,
            is_correct=is_correct,
        )

        answers = self.db.list_assessment_answers(assessment_id)
        if len(answers) >= QUESTIONS_PER_ASSESSMENT:
            summary = self.finalize_assessment(assessment_id)
            return is_correct, summary

        return is_correct, None

    @staticmethod
    def _estimate_topic_skill(difficulty: str, is_correct: bool) -> Tuple[str, float, bool]:
        """Compute topic level, numeric proficiency score (0-100), and gap boolean."""
        if is_correct:
            score = DIFFICULTY_WEIGHTS.get(difficulty, 60.0)
            if difficulty == "advanced":
                level = "advanced"
            elif difficulty == "intermediate":
                level = "intermediate"
            else:
                level = "beginner"
        else:
            if difficulty == "advanced":
                score = 50.0
                level = "beginner"
            elif difficulty == "intermediate":
                score = 35.0
                level = "beginner"
            else:
                score = 20.0
                level = "novice"

        has_gap = score < SKILL_GAP_THRESHOLD
        return level, score, has_gap

    @staticmethod
    def _compute_topic_confidence(
        difficulty: str, is_correct: bool, prior_attempts_count: int
    ) -> float:
        """Calculate confidence percentage (0-100) for a single-question adaptive estimate."""
        base = 78.0 if difficulty == "advanced" else (68.0 if difficulty == "intermediate" else 58.0)
        if not is_correct:
            base -= 8.0
        retake_bonus = min(18.0, prior_attempts_count * 6.0)
        return round(min(98.0, max(35.0, base + retake_bonus)), 1)

    def finalize_assessment(self, assessment_id: int) -> AssessmentSummary:
        """Compute overall score, persist topic skill estimates/confidence, and return transparent summary."""
        assessment = self.db.get_assessment(assessment_id)
        if assessment is None:
            raise ValueError(f"Assessment id={assessment_id} not found.")

        answers = self.db.list_assessment_answers(assessment_id)
        if not answers:
            raise ValueError(f"Cannot finalize assessment id={assessment_id} with zero answers.")

        student_id = int(assessment["student_id"])
        domain_id = str(assessment["domain_id"])

        prior_completed = [
            a for a in self.db.list_student_assessments(student_id=student_id, domain_id=domain_id)
            if int(a["id"]) < int(assessment_id)
        ]
        prior_q_ids: Set[str] = set()
        for prev in prior_completed:
            for prev_ans in self.db.list_assessment_answers(int(prev["id"])):
                prior_q_ids.add(str(prev_ans["question_id"]))

        topic_estimates: List[TopicSkillEstimate] = []
        correct_count = 0
        total_score = 0.0
        strong_topics: List[str] = []
        weak_topics: List[str] = []
        progression: List[str] = []
        unseen_used = 0

        for ans in answers:
            topic = str(ans["topic"])
            difficulty = str(ans["difficulty"])
            question_id = str(ans["question_id"])
            is_correct = bool(int(ans["is_correct"]))
            if is_correct:
                correct_count += 1
            if question_id not in prior_q_ids:
                unseen_used += 1

            progression.append(f"{difficulty} ({'correct' if is_correct else 'missed'})")
            level, score, has_gap = self._estimate_topic_skill(difficulty, is_correct)
            confidence = self._compute_topic_confidence(
                difficulty=difficulty,
                is_correct=is_correct,
                prior_attempts_count=len(prior_completed),
            )
            total_score += score

            if has_gap:
                weak_topics.append(topic)
            else:
                strong_topics.append(topic)

            self.db.upsert_student_skill(
                student_id=student_id,
                domain_id=domain_id,
                topic=topic,
                estimated_level=level,
                proficiency_score=score,
                has_skill_gap=has_gap,
                confidence_score=confidence,
            )

            topic_estimates.append(
                TopicSkillEstimate(
                    topic=topic,
                    estimated_level=level,
                    proficiency_score=score,
                    has_skill_gap=has_gap,
                    question_difficulty=difficulty,
                    answered_correctly=is_correct,
                    confidence_score=confidence,
                )
            )

        overall_score = round(total_score / len(answers), 2)
        avg_confidence = round(
            sum(t.confidence_score for t in topic_estimates) / len(topic_estimates), 1
        )
        self.db.complete_assessment(assessment_id=assessment_id, overall_score=overall_score)

        weak_label = ", ".join(weak_topics) if weak_topics else "None"
        strong_label = ", ".join(strong_topics) if strong_topics else "Developing baseline"
        narrative = (
            f"Completed {len(answers)} adaptive questions ({correct_count} correct, overall score {overall_score:.1f}%). "
            f"Difficulty adapted across steps: {' -> '.join(progression)}. "
            f"Strong areas: {strong_label}. Focus topics identified: {weak_label}. "
            f"Unseen questions used: {unseen_used}/{len(answers)} (avg estimate confidence {avg_confidence:.0f}%)."
        )
        diagnostic = AssessmentDiagnosticSummary(
            assessment_id=assessment_id,
            domain_id=domain_id,
            overall_score=overall_score,
            difficulty_progression=tuple(progression),
            strong_topics=tuple(strong_topics),
            weak_topics=tuple(weak_topics),
            average_confidence=avg_confidence,
            unseen_questions_used=unseen_used,
            narrative_summary=narrative,
        )

        logger.info(
            "Finalized assessment id=%d student_id=%d domain=%s overall_score=%.2f",
            assessment_id,
            student_id,
            domain_id,
            overall_score,
        )

        return AssessmentSummary(
            assessment_id=assessment_id,
            student_id=student_id,
            domain_id=domain_id,
            overall_score=overall_score,
            total_questions=len(answers),
            correct_count=correct_count,
            topic_estimates=tuple(topic_estimates),
            diagnostic=diagnostic,
        )

    def get_diagnostic_summary(self, assessment_id: int) -> Optional[AssessmentDiagnosticSummary]:
        """Reconstruct a transparent diagnostic summary for a completed assessment."""
        assessment = self.db.get_assessment(assessment_id)
        if assessment is None or assessment["status"] != "completed":
            return None
        answers = self.db.list_assessment_answers(assessment_id)
        if not answers:
            return None

        student_id = int(assessment["student_id"])
        domain_id = str(assessment["domain_id"])
        skills = {
            str(s["topic"]): s for s in self.db.get_student_skills(student_id, domain_id)
        }
        progression: List[str] = []
        strong_topics: List[str] = []
        weak_topics: List[str] = []
        confs: List[float] = []
        correct_count = 0

        for ans in answers:
            topic = str(ans["topic"])
            diff = str(ans["difficulty"])
            ok = bool(int(ans["is_correct"]))
            if ok:
                correct_count += 1
            progression.append(f"{diff} ({'correct' if ok else 'missed'})")
            _, _, has_gap = self._estimate_topic_skill(diff, ok)
            if has_gap:
                weak_topics.append(topic)
            else:
                strong_topics.append(topic)
            confs.append(float(skills.get(topic, {}).get("confidence_score") or 60.0))

        overall = float(assessment.get("overall_score") or 0.0)
        avg_conf = round(sum(confs) / len(confs), 1)
        return AssessmentDiagnosticSummary(
            assessment_id=assessment_id,
            domain_id=domain_id,
            overall_score=overall,
            difficulty_progression=tuple(progression),
            strong_topics=tuple(strong_topics),
            weak_topics=tuple(weak_topics),
            average_confidence=avg_conf,
            unseen_questions_used=len(answers),
            narrative_summary=(
                f"Evaluated {len(answers)} topics ({correct_count} correct, {overall:.1f}%). "
                f"Adaptive path: {' -> '.join(progression)}."
            ),
        )
