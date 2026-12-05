"""Canonical writing modes, readiness criteria, and prerequisite order."""

from __future__ import annotations

from enum import StrEnum


class AuthoringTarget(StrEnum):
    GLOBAL_OUTLINE = "core_documents/global_outline.md"
    PART_OUTLINES = "core_documents/part_outlines.md"
    CHARACTER_SHEETS = "core_documents/character_sheets.md"
    NARRATIVE_RULES = "core_documents/narrative_rules.md"
    MANUSCRIPT = "manuscript"


CORE_DOCUMENTS = tuple(target.value for target in AuthoringTarget if target is not AuthoringTarget.MANUSCRIPT)
CRITERIA = {
    AuthoringTarget.GLOBAL_OUTLINE.value: ("plot_progression", "conflict", "ending", "required_setup"),
    AuthoringTarget.PART_OUTLINES.value: ("all_units", "transitions", "late_progression"),
    AuthoringTarget.CHARACTER_SHEETS.value: ("roles", "relationships", "motivation", "character_settings", "character_change"),
    AuthoringTarget.NARRATIVE_RULES.value: ("point_of_view", "tone", "expression", "narration", "exceptions"),
}
DEPENDENCIES = {
    AuthoringTarget.GLOBAL_OUTLINE: (),
    AuthoringTarget.PART_OUTLINES: (AuthoringTarget.GLOBAL_OUTLINE,),
    AuthoringTarget.CHARACTER_SHEETS: (AuthoringTarget.GLOBAL_OUTLINE, AuthoringTarget.PART_OUTLINES),
    AuthoringTarget.NARRATIVE_RULES: (AuthoringTarget.GLOBAL_OUTLINE, AuthoringTarget.PART_OUTLINES),
    AuthoringTarget.MANUSCRIPT: tuple(AuthoringTarget(path) for path in CORE_DOCUMENTS),
}
