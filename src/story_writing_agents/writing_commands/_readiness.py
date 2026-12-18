"""Deterministic structural checks over host-observed Markdown."""

from __future__ import annotations

from collections.abc import Iterable

from markdown_it import MarkdownIt
from markdown_it.token import Token

from ..document_modes import AuthoringTarget, CRITERIA, DEPENDENCIES
from ..writing_outline import declared_outline_preset
from ..writing_artifacts.outline_review import OUTLINE_REVIEW_PATH
from ._contracts import (
    AskSpecialist,
    CommitDocuments,
    DocumentRevision,
    OpenDocument,
    ReviewDocument,
    WarningCode,
    WritingArguments,
    WritingWarning,
)


_SECTION_LABELS = {
    "plot_progression": "줄거리 전개",
    "conflict": "갈등",
    "ending": "결말",
    "required_setup": "필수 설정",
    "all_units": "전체 구성",
    "transitions": "전환",
    "late_progression": "후반부 전개",
    "roles": "역할",
    "relationships": "관계",
    "motivation": "동기",
    "character_settings": "인물 설정",
    "character_change": "인물 변화",
    "point_of_view": "시점",
    "tone": "어조",
    "expression": "표현",
    "narration": "서술",
    "exceptions": "예외",
    "evidence": "근거",
}


def _mode(path: str) -> AuthoringTarget:
    return AuthoringTarget.MANUSCRIPT if path.startswith("manuscript/") else AuthoringTarget(path)


def command_readiness_paths(
    arguments: WritingArguments, *, commit_paths: tuple[str, ...] = ()
) -> tuple[str, ...]:
    """Select prerequisite paths, including a Review/Commit core target itself."""

    if isinstance(arguments, OpenDocument):
        modes = (arguments.mode,)
    elif isinstance(arguments, AskSpecialist):
        modes = () if arguments.mode is None else (arguments.mode,)
    elif isinstance(arguments, CommitDocuments):
        modes = tuple(_mode(path) for path in commit_paths if path != OUTLINE_REVIEW_PATH)
    elif isinstance(arguments, ReviewDocument):
        modes = (_mode(arguments.target.path),)
    else:
        modes = (_mode(arguments.path),)
    selected = dict.fromkeys(dependency.value for mode in modes for dependency in DEPENDENCIES[mode])
    if isinstance(arguments, (ReviewDocument, CommitDocuments)):
        selected.update(
            (mode.value, None) for mode in modes if mode is not AuthoringTarget.MANUSCRIPT
        )
    return tuple(selected)


def inspect_readiness(
    paths: tuple[str, ...], documents: dict[str, DocumentRevision]
) -> tuple[WritingWarning, ...]:
    """Find missing core documents or incomplete sections in dependency order."""

    if not paths:
        return ()
    parser = MarkdownIt("commonmark")
    return tuple(warning for path in paths for warning in _document_warnings(parser, documents[path]))


def _document_warnings(parser: MarkdownIt, revision: DocumentRevision) -> Iterable[WritingWarning]:
    if revision.text is None:
        yield WritingWarning(WarningCode.MISSING_DOCUMENT, revision.path, None)
        return

    if revision.path == AuthoringTarget.GLOBAL_OUTLINE and declared_outline_preset(revision.text) is not None:
        # Preset completion belongs to Outline Help. It is guidance, not a
        # preflight condition for saving, committing or continuing to write.
        return
    sections = _sections(parser.parse(revision.text))
    for name in (*CRITERIA[revision.path], "evidence"):
        title = name.replace("_", " ").title()
        matches = sections.get(_heading(title), []) + sections.get(_SECTION_LABELS[name], [])
        if any(has_body for _, has_body in matches):
            continue
        if name == "evidence":
            code = WarningCode.MISSING_EVIDENCE
        else:
            code = WarningCode.EMPTY_SECTION if matches else WarningCode.MISSING_SECTION
        line = matches[0][0] if matches else None
        yield WritingWarning(code, revision.path, revision.sha256, title, line)


def _sections(tokens: list[Token]) -> dict[str, list[tuple[int, bool]]]:
    sections: dict[str, list[tuple[int, bool]]] = {}
    active: list[tuple[int, str, int, int]] = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.level == 0:
            level = int(token.tag[1:])
            while active and active[-1][0] >= level:
                _record_section(sections, active.pop(), tokens, index)
            assert token.map is not None
            active.append((level, _heading(_inline_text(tokens[index + 1])), token.map[0] + 1, index + 3))
    for section in active:
        _record_section(sections, section, tokens, len(tokens))
    return sections


def _record_section(
    sections: dict[str, list[tuple[int, bool]]],
    section: tuple[int, str, int, int],
    tokens: list[Token],
    end: int,
) -> None:
    _, heading, line, start = section
    in_heading = False
    content = False
    for token in tokens[start:end]:
        if token.type == "heading_open":
            in_heading = True
        elif token.type == "heading_close":
            in_heading = False
        elif not in_heading:
            if token.type == "inline" and _inline_text(token).strip():
                content = True
                break
            if token.type in {"fence", "code_block"} and token.content.strip():
                content = True
                break
    sections.setdefault(heading, []).append((line, content))


def _inline_text(token: Token) -> str:
    return "".join(
        child.content
        for child in token.children or ()
        if child.type in {"text", "code_inline", "image"}
    )


def _heading(text: str) -> str:
    return " ".join(text.replace("_", " ").split()).casefold()
