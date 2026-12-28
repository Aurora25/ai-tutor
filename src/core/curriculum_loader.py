"""Curriculum and theme loader with structural validation and grade-namespace isolation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class CurriculumValidationError(ValueError):
    """Raised when a curriculum bundle fails structural validation."""


@dataclass(frozen=True)
class CurriculumBundle:
    grade_level: int
    lesson_plan: dict[str, Any]
    skills_by_id: dict[str, dict[str, Any]]
    exercises_by_id: dict[str, dict[str, Any]]
    drills_by_id: dict[str, dict[str, Any]]
    drills_by_character: dict[str, dict[str, Any]] = field(default_factory=dict)
    spelling_words_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)

    def paper_exercises(self) -> list[dict[str, Any]]:
        """Return all exercises that expect a handwritten paper_photo submission."""
        return [
            ex for ex in self.exercises_by_id.values()
            if ex.get("response_mode") == "paper_photo"
        ]

    def spelling_words(self) -> list[dict[str, Any]]:
        """Return all spelling words loaded for this grade."""
        return list(self.spelling_words_by_id.values())

    def get_drill_for_character(self, character: str) -> dict[str, Any] | None:
        return self.drills_by_character.get(character) or self.drills_by_character.get(character.lower())


def load_theme(themes_dir: Path, theme_id: str = "blank") -> dict[str, Any]:
    """Load a theme config JSON by ID, defaulting to blank.theme.json."""
    safe_id = "".join(c for c in theme_id if c.isalnum() or c in ("-", "_")) or "blank"
    theme_path = themes_dir / f"{safe_id}.theme.json"
    if not theme_path.exists():
        theme_path = themes_dir / "blank.theme.json"
    with theme_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    for key in ("theme_id", "name", "tokens", "labels", "assets"):
        if key not in data:
            raise CurriculumValidationError(f"Theme {theme_path.name} missing required key: {key}")
    return data


def load_curriculum(curriculum_dir: Path, grade_level: int = 1) -> CurriculumBundle:
    """Load and validate a grade-namespaced curriculum bundle."""
    grade_dir = curriculum_dir / f"grade-{grade_level}"
    plan_path = grade_dir / "lesson-plan.json"
    if not plan_path.exists():
        raise CurriculumValidationError(f"Missing lesson plan at {plan_path}")

    with plan_path.open("r", encoding="utf-8") as fh:
        lesson_plan = json.load(fh)

    if lesson_plan.get("grade_level") != grade_level:
        raise CurriculumValidationError(
            f"Lesson plan grade_level {lesson_plan.get('grade_level')} does not match requested grade {grade_level}"
        )

    skills_by_id: dict[str, dict[str, Any]] = {}
    for skill in lesson_plan.get("skills", []):
        skill_id = skill.get("skill_id")
        if not skill_id:
            raise CurriculumValidationError("Skill entry missing skill_id")
        if skill_id in skills_by_id:
            raise CurriculumValidationError(f"Duplicate skill_id: {skill_id}")
        skills_by_id[skill_id] = skill

    # Validate prerequisite references
    for skill_id, skill in skills_by_id.items():
        for prereq in skill.get("prerequisites", []):
            if prereq not in skills_by_id:
                raise CurriculumValidationError(
                    f"Skill '{skill_id}' references unknown prerequisite '{prereq}'"
                )

    # Load remediation drills
    drills_by_id: dict[str, dict[str, Any]] = {}
    drills_by_character: dict[str, dict[str, Any]] = {}
    for rel_path in lesson_plan.get("remediation_sources", []):
        drill_path = grade_dir / rel_path
        if not drill_path.exists():
            raise CurriculumValidationError(f"Missing remediation source: {drill_path}")
        with drill_path.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
        for drill in payload.get("drills", []):
            rem_id = drill.get("remediation_id")
            if not rem_id:
                raise CurriculumValidationError(f"Drill in {rel_path} missing remediation_id")
            drills_by_id[rem_id] = drill
            char = drill.get("character")
            if char:
                drills_by_character[char] = drill

    # Load exercise banks
    exercises_by_id: dict[str, dict[str, Any]] = {}
    for rel_path in lesson_plan.get("exercise_sources", []):
        ex_path = grade_dir / rel_path
        if not ex_path.exists():
            raise CurriculumValidationError(f"Missing exercise source: {ex_path}")
        with ex_path.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
        for ex in payload.get("exercises", []):
            ex_id = ex.get("exercise_id")
            skill_id = ex.get("skill_id")
            if not ex_id or not skill_id:
                raise CurriculumValidationError(f"Exercise in {rel_path} missing exercise_id or skill_id")
            if skill_id not in skills_by_id:
                raise CurriculumValidationError(
                    f"Exercise '{ex_id}' references unknown skill_id '{skill_id}'"
                )
            if ex_id in exercises_by_id:
                raise CurriculumValidationError(f"Duplicate exercise_id: {ex_id}")
            ex_with_meta = dict(ex)
            ex_with_meta["grade_level"] = grade_level
            ex_with_meta["skill_title"] = skills_by_id[skill_id].get("title", skill_id)
            ex_with_meta["subject"] = skills_by_id[skill_id].get("subject", "general")
            exercises_by_id[ex_id] = ex_with_meta

    # Load spelling word banks (optional for backward compatibility)
    spelling_words_by_id: dict[str, dict[str, Any]] = {}
    for rel_path in lesson_plan.get("spelling_sources", []):
        sp_path = grade_dir / rel_path
        if not sp_path.exists():
            raise CurriculumValidationError(f"Missing spelling source: {sp_path}")
        with sp_path.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
        for entry in payload.get("words", []):
            word_id = entry.get("word_id")
            word = entry.get("word")
            skill_id = entry.get("skill_id")
            if not word_id or not word or not skill_id:
                raise CurriculumValidationError(
                    f"Spelling word in {rel_path} missing word_id, word, or skill_id"
                )
            if skill_id not in skills_by_id:
                raise CurriculumValidationError(
                    f"Spelling word '{word_id}' references unknown skill_id '{skill_id}'"
                )
            if word_id in spelling_words_by_id:
                raise CurriculumValidationError(f"Duplicate spelling word_id: {word_id}")
            word_with_meta = dict(entry)
            word_with_meta["word"] = str(word).strip()
            word_with_meta["grade_level"] = grade_level
            word_with_meta["skill_title"] = skills_by_id[skill_id].get("title", skill_id)
            word_with_meta["subject"] = skills_by_id[skill_id].get("subject", "ela")
            word_with_meta.setdefault("source", "curriculum")
            word_with_meta.setdefault("is_rule_exception", False)
            word_with_meta.setdefault("phonics_chunks", [])
            word_with_meta.setdefault("watch_reversals", [])
            word_with_meta.setdefault("difficulty", "standard")
            spelling_words_by_id[word_id] = word_with_meta

    return CurriculumBundle(
        grade_level=grade_level,
        lesson_plan=lesson_plan,
        skills_by_id=skills_by_id,
        exercises_by_id=exercises_by_id,
        drills_by_id=drills_by_id,
        drills_by_character=drills_by_character,
        spelling_words_by_id=spelling_words_by_id,
    )
