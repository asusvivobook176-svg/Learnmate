"""Explainer Agent using IBM Granite with English/Tamil and 5-part Explainable Recommendations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from core.logger import get_logger
from services.watsonx_granite import GraniteGenerationResult, WatsonxGraniteClient


logger = get_logger(__name__)


@dataclass(frozen=True)
class BilingualExplanation:
    """English and Tamil explanation pair with explicit IBM Granite / fallback attribution."""

    explanation_en: str
    explanation_ta: str
    used_fallback: bool
    source_label: str


@dataclass(frozen=True)
class DetailedCourseExplanation:
    """Five-part Explainable Recommendation output in English and Tamil."""

    why_selected: str
    skill_gap_addressed: str
    prerequisites_satisfied: str
    career_goal_alignment: str
    postponed_comparison: str
    explanation_en: str
    explanation_ta: str
    used_fallback: bool
    source_label: str


class ExplainerAgent:
    """Generates student-friendly explanations in English and Tamil via IBM Granite."""

    def __init__(self, granite_client: Optional[WatsonxGraniteClient] = None) -> None:
        self.granite = granite_client or WatsonxGraniteClient()

    @staticmethod
    def _parse_bilingual_output(raw_text: str) -> tuple[str, str]:
        """Extract EN: and TA: sections from IBM Granite output."""
        en_text = ""
        ta_text = ""
        if "EN:" in raw_text and "TA:" in raw_text:
            after_en = raw_text.split("EN:", 1)[1]
            en_part, ta_part = after_en.split("TA:", 1)
            en_text = en_part.strip()
            ta_text = ta_part.strip()
        return en_text, ta_text

    def explain_course_recommendation_detailed(
        self,
        student_name: str,
        career_goal: str,
        course_title: str,
        topic: str,
        difficulty: str,
        duration_hours: float,
        prerequisites: Sequence[str],
        unlocks_courses: Sequence[str],
        has_skill_gap: bool,
        proficiency_score: float,
        postponed_note: str = "",
    ) -> DetailedCourseExplanation:
        """Produce a structured 5-part explainable recommendation plus EN/TA prose."""
        prereq_text = ", ".join(prerequisites) if prerequisites else "None (entry-level)"
        unlocks_text = ", ".join(unlocks_courses) if unlocks_courses else "Domain milestone readiness"
        gap_status = "identified skill gap" if has_skill_gap else "skill reinforcement"

        why_selected = (
            f"Selected {course_title} ({difficulty}, {duration_hours:.0f}h) to directly address "
            f"{topic} at the right difficulty and weekly pacing."
        )
        skill_gap_addressed = (
            f"Closes your {topic} skill gap (current score {proficiency_score:.0f}%)."
            if has_skill_gap
            else f"Strengthens {topic} mastery beyond your current {proficiency_score:.0f}% baseline."
        )
        prerequisites_satisfied = (
            f"Incoming prerequisites satisfied ({prereq_text}); unlocks {unlocks_text}."
        )
        career_goal_alignment = (
            f"Builds core competencies required for your {career_goal or 'target'} career goal."
        )
        postponed_comparison = (
            postponed_note.strip()
            if postponed_note.strip()
            else (
                "Higher-tier or already-mastered modules in your catalog were scheduled later "
                "or skipped so you focus first on immediate skill gaps without overloading your week."
            )
        )

        prompt = (
            "You are LearnMate, an explainable AI learning coach powered by IBM Granite.\n"
            "Write a concise bilingual explanation covering: why this course was selected, the skill gap "
            "it closes, prerequisites satisfied/unlocked, career goal alignment, and why other courses were "
            "postponed or skipped.\n"
            "Provide the answer strictly in this format:\n"
            "EN: <English explanation>\n"
            "TA: <Tamil explanation>\n\n"
            f"Student: {student_name}\n"
            f"Career Goal: {career_goal}\n"
            f"Course: {course_title}\n"
            f"Topic: {topic} ({gap_status}, score {proficiency_score:.0f}%)\n"
            f"Difficulty: {difficulty}, Duration: {duration_hours:.1f} hours\n"
            f"Incoming Prerequisites: {prereq_text}\n"
            f"Unlocks Downstream Courses: {unlocks_text}\n"
            f"Postponed/Skipped Context: {postponed_comparison}\n"
        )

        def build_offline_fallback() -> str:
            en = (
                f"{why_selected} {skill_gap_addressed} {prerequisites_satisfied} "
                f"{career_goal_alignment} {postponed_comparison}"
            )
            ta = (
                f"உங்கள் {career_goal or 'தொழில்'} இலக்கை அடைய '{course_title}' தேர்ந்தெடுக்கப்பட்டது. "
                f"இது {topic} ({proficiency_score:.0f}%) திறன் இடைவெளியை நிரப்புகிறது; "
                f"அடிப்படை தேவைகள் ({prereq_text}) பூர்த்தி செய்யப்பட்டு அடுத்த நிலை ({unlocks_text}) திறக்கப்படுகிறது. "
                f"வாராந்திர நேர சமநிலையைக் காக்க பிற உயர்மட்ட பாடங்கள் பின்னர் திட்டமிடப்பட்டுள்ளன."
            )
            return f"EN: {en}\nTA: {ta}"

        result: GraniteGenerationResult = self.granite.generate_with_fallback(
            prompt=prompt,
            fallback_builder=build_offline_fallback,
            max_new_tokens=340,
            temperature=0.25,
        )

        en_text, ta_text = self._parse_bilingual_output(result.text)
        if not en_text or not ta_text:
            fallback_en, fallback_ta = self._parse_bilingual_output(build_offline_fallback())
            en_text = en_text or fallback_en
            ta_text = ta_text or fallback_ta

        return DetailedCourseExplanation(
            why_selected=why_selected,
            skill_gap_addressed=skill_gap_addressed,
            prerequisites_satisfied=prerequisites_satisfied,
            career_goal_alignment=career_goal_alignment,
            postponed_comparison=postponed_comparison,
            explanation_en=en_text,
            explanation_ta=ta_text,
            used_fallback=result.used_fallback,
            source_label=result.source_label,
        )

    def explain_course_recommendation(
        self,
        student_name: str,
        career_goal: str,
        course_title: str,
        topic: str,
        difficulty: str,
        duration_hours: float,
        prerequisites: Sequence[str],
        has_skill_gap: bool,
        proficiency_score: float,
        unlocks_courses: Sequence[str] = (),
        postponed_note: str = "",
    ) -> BilingualExplanation:
        """Explain why a specific course is recommended in English and Tamil."""
        detailed = self.explain_course_recommendation_detailed(
            student_name=student_name,
            career_goal=career_goal,
            course_title=course_title,
            topic=topic,
            difficulty=difficulty,
            duration_hours=duration_hours,
            prerequisites=prerequisites,
            unlocks_courses=unlocks_courses,
            has_skill_gap=has_skill_gap,
            proficiency_score=proficiency_score,
            postponed_note=postponed_note,
        )
        return BilingualExplanation(
            explanation_en=detailed.explanation_en,
            explanation_ta=detailed.explanation_ta,
            used_fallback=detailed.used_fallback,
            source_label=detailed.source_label,
        )

    def explain_roadmap_change(
        self,
        student_name: str,
        domain_name: str,
        trigger_reason: str,
        preserved_courses: Sequence[str],
        new_weekly_hours: float,
        estimated_weeks: int,
    ) -> BilingualExplanation:
        """Explain why the roadmap was dynamically updated in English and Tamil."""
        preserved_count = len(preserved_courses)
        preserved_label = ", ".join(preserved_courses) if preserved_courses else "None yet"

        prompt = (
            "You are LearnMate, an empathetic AI learning coach.\n"
            "Explain in 2-3 simple, encouraging sentences why the student's learning roadmap was updated and "
            "reassure them that completed modules were preserved.\n"
            "Format strictly as:\n"
            "EN: <English explanation>\n"
            "TA: <Tamil explanation>\n\n"
            f"Student: {student_name}\n"
            f"Domain: {domain_name}\n"
            f"Reason for Replanning: {trigger_reason}\n"
            f"Preserved Completed Courses ({preserved_count}): {preserved_label}\n"
            f"Updated Pace: {new_weekly_hours:.1f} hrs/week across {estimated_weeks} week(s)\n"
        )

        def build_offline_fallback() -> str:
            en = (
                f"Your {domain_name} roadmap was updated because: {trigger_reason}. "
                f"All {preserved_count} completed module(s) were preserved, and your remaining plan "
                f"is paced realistically at {new_weekly_hours:.1f} hours/week across {estimated_weeks} week(s)."
            )
            ta = (
                f"உங்கள் {domain_name} கற்றல் பாதை மாற்றப்பட்டுள்ளது (காரணம்: {trigger_reason}). "
                f"நீங்கள் முடித்த {preserved_count} பாடங்களும் பாதுகாக்கப்பட்டுள்ளன; மீதமுள்ள பாடங்கள் "
                f"வாரத்திற்கு {new_weekly_hours:.1f} மணி நேரமாக {estimated_weeks} வாரங்களுக்கு திட்டமிடப்பட்டுள்ளன."
            )
            return f"EN: {en}\nTA: {ta}"

        result: GraniteGenerationResult = self.granite.generate_with_fallback(
            prompt=prompt,
            fallback_builder=build_offline_fallback,
            max_new_tokens=300,
            temperature=0.25,
        )

        en_text, ta_text = self._parse_bilingual_output(result.text)
        if not en_text or not ta_text:
            fallback_en, fallback_ta = self._parse_bilingual_output(build_offline_fallback())
            en_text = en_text or fallback_en
            ta_text = ta_text or fallback_ta

        return BilingualExplanation(
            explanation_en=en_text,
            explanation_ta=ta_text,
            used_fallback=result.used_fallback,
            source_label=result.source_label,
        )
