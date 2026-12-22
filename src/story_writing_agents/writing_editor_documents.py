"""Document navigation and the native editor's visible rail selection."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from unicodedata import name as unicode_name

from terminal_text_input import input_text_units

from .writing_editor_canvas import EditorCanvas, cells, clean, clip


@dataclass(frozen=True, slots=True)
class RailDocument:
    mode: str
    path: str
    label: str
    key: str
    group: str = ""

    @property
    def target(self) -> str:
        return "open:" + self.path


def _label(name: str) -> str:
    words = clean(name).replace("-", " ").replace("_", " ").split()
    return " ".join(word[:1].upper() + word[1:] for word in words)


def _part_label(name: str) -> str:
    prefix, separator, number = name.partition("-")
    if prefix == "part" and separator and number.isascii() and number.isdigit():
        return "제" + (number.lstrip("0") or "0") + "부"
    return _label(name)


def _paint_row_label(plane: EditorCanvas, y: int, x: int, text: str, width: int, ink: str, bold: bool) -> None:
    if not bold or text.isascii():
        plane.put(y, x, text, width, ink=ink, bold=bold)
        return
    # The document title's Hangul fallback is Regular even when its state marker is Bold.
    text = clip(text, width)
    for unit in input_text_units(text):
        glyph = text[unit.start:unit.end]
        plane.put(y, x, glyph, ink=ink, bold=not unicode_name(glyph[0], "").startswith("HANGUL "))
        x += cells(glyph)


class DocumentRail:
    """Keep keyboard selection and list scrolling separate from the open writing buffer."""

    def __init__(self, modes: Iterable[tuple[str, str]], paths: tuple[str, ...], current: str) -> None:
        self.core = tuple(RailDocument(mode, mode, label, str(i + 1)) for i, (mode, label) in
                          enumerate((m, label) for m, label in modes if m != "manuscript"))
        keys = "1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ"[len(self.core):]
        manuscripts = []
        for i, path in enumerate(paths):
            p = PurePosixPath(path)
            group = _part_label(p.parent.name) if p.parent.name not in ("manuscript", "manuscripts") else ""
            manuscripts.append(RailDocument("manuscript", path, _label(p.stem), keys[i % len(keys)], group))
        self.manuscripts = tuple(manuscripts)
        self.documents = (*self.core, *self.manuscripts)
        self.by_target = {doc.target: doc for doc in self.documents}
        self.focus = next((i for i, doc in enumerate(self.documents) if doc.path == current), 0)
        self.start = max(0, self.focus - len(self.core) - 4)
        self.compact_first = self.focus < len(self.core) + 1
        self.page_size = 5
        self._middle_size = 4
        self._first_count = 1
        self.end = 0
        self.visible_keys: dict[str, str] = {}
        self.scroll_area: tuple[int, int, int, int] | None = None
        self._size: tuple[bool, int] | None = None

    def locate(self, *, compact: bool) -> None:
        pos = self.focus - len(self.core)
        if compact:
            self.compact_first = pos < self._first_count
        if pos < 0 or compact and self.compact_first:
            self.start = 0
        elif pos < self.start:
            self.start = pos
        else:
            self.start = max(self.start, self._first_for(pos, self.page_size))
            if compact and not self.compact_first:
                last_page = self._first_for(len(self.manuscripts) - 1, self.page_size)
                if self.start < last_page:
                    self.start = min(last_page, max(self.start, self._first_for(pos, self._middle_size)))

    def _first_for(self, last: int, capacity: int) -> int:
        """Fit the last requested document, counting headers between different parts."""
        start, remaining = last, capacity - 1
        while start > 0:
            cost = 1 + (self.manuscripts[start].group != self.manuscripts[start - 1].group)
            if cost > remaining:
                break
            remaining -= cost
            start -= 1
        return max(0, start)

    def move(self, key: str, *, compact: bool) -> None:
        if not self.documents:
            return
        if key == "home":
            self.focus = 0
        elif key == "end":
            self.focus = len(self.documents) - 1
        else:
            self.focus = (self.focus + (-1 if key in {"up", "shift_tab"} else 1)) % len(self.documents)
        self.locate(compact=compact)

    def page(self, step: int, *, compact: bool, wheel: bool = False) -> None:
        if not self.manuscripts:
            return
        if compact and self.compact_first and step > 0:
            if self.end >= len(self.manuscripts):
                return
            self.compact_first, self.start = False, self.end
        elif compact and self.start <= self._first_count and step < 0:
            self.compact_first, self.start = True, 0
        else:
            limit = self._first_for(len(self.manuscripts) - 1, self.page_size)
            if wheel:
                target = self.start + step
            elif step > 0:
                target = max(self.start + 1, self.end)
            else:
                target = self._first_for(self.start - 1, self.page_size)
                if compact:
                    target = max(self._first_count, target)
            self.start = min(limit, max(0, target))
        if not wheel:
            self.focus = 0 if compact and self.compact_first else len(self.core) + self.start

    def _row(
        self, plane: EditorCanvas, doc: RailDocument, y: int, left: int, width: int, *,
        active: str, dirty: set[str], navigating: bool, hover: str | None, pressed: str | None,
    ) -> None:
        if not 0 <= y < plane.height or width < 1:
            return
        selected = doc.path == active
        state = ("!" if doc.target == pressed else "+" if doc.target == hover else
                 ">" if navigating and self.documents[self.focus] is doc else " ")
        if state == "!":
            bg, fg, bold = "accent", "white", True
        elif selected:
            bg, fg, bold = "accentSoft", "accent", True
        elif state == ">":
            bg, fg, bold = "paper", "accent", True
        else:
            bg, fg, bold = ("paper" if state == "+" else "side"), "ink", False
        plane.fill(left, y, width, 1, bg)
        plane.hit(y, left, width, doc.target)
        self.visible_keys[doc.key] = doc.target
        cap = f"<{doc.key}>"
        suffix = " ~" if doc.path in dirty else ""
        label = clip(doc.label, width - 4 - len(cap) - len(suffix)) + suffix
        _paint_row_label(plane, y, left, ("*" if selected else " ") + state + " " + label, width, fg, bold)
        plane.put(y, left + width - len(cap), cap, ink="white" if state == "!" else "accent" if navigating else "subtle")

    def paint(
        self, plane: EditorCanvas, *, compact: bool, session: str, active: str, dirty: set[str],
        navigating: bool, hover: str | None, pressed: str | None,
    ) -> None:
        self.visible_keys.clear()
        self.scroll_area = None
        height = plane.height
        left = 2 if compact else 1
        width = max(1, plane.width - left * 2) if compact else 23
        framed = compact and plane.width >= 36 and height >= 12
        bottom = height - (2 if framed else 1) if compact else height - 3
        if compact:
            self._middle_size = min(4, max(1, bottom - 7))
            first_manuscript_row = 5 + len(self.core)
            first_slots = min(5, max(0, bottom - first_manuscript_row - int(not framed)))
            self._first_count = min(first_slots, len(self.manuscripts))
            while self._first_count and self._first_for(self._first_count - 1, first_slots) > 0:
                self._first_count -= 1
            if self._size != (compact, height):
                self.compact_first = self.focus < len(self.core) + self._first_count
            plane.fill(1, 2, plane.width - 2, max(0, height - 2), "side")
            if framed:
                plane.put(2, left, "─" * width, ink="edge")
            plane.put(2, left, "문서", max(1, width - 15), bold=True)
            plane.button(left + max(0, width - 14), 2, min(14, width), 1, "뒤로", "Esc", "documents-back", bounds=True)
            core_heading = (3 if height >= 5 + len(self.core) else 2) if self.compact_first else None
            group_row = 4 + len(self.core) if self.compact_first else 3
            first = group_row + 1
            limit = first_slots if self.compact_first else min(5, max(1, bottom - first - 1))
        else:
            tall = height >= 28
            plane.put(4, 2, "집필 세션", width - 1, ink="muted", bold=True)
            plane.put(5, 2, clean(session) or "집필 세션", width - 1, bold=True)
            if tall:
                plane.put(6, 2, "─" * (width - 2), ink="line")
            core_heading = 7 if tall else 6
            group_row = 14 if tall else 12
            first = group_row + 2
            limit = min(5, max(1, height - first - 8))
            plane.put(group_row - (2 if tall else 1), 2, "─" * (width - 2), ink="line")
        if core_heading is not None:
            if not compact or core_heading >= 3:
                plane.put(core_heading, 2, "핵심 문서", width - 1, ink="muted", bold=True)
            for i, doc in enumerate(self.core):
                self._row(plane, doc, core_heading + i + 1, left, width, active=active, dirty=dirty,
                          navigating=navigating, hover=hover, pressed=pressed)
        self.page_size = min(5, max(1, height - 6)) if compact else limit
        if self._size != (compact, height):
            self.locate(compact=compact)
            self._size = compact, height
        max_start = self._first_for(len(self.manuscripts) - 1, self.page_size)
        self.start = min(self.start, max_start) if not compact or not self.compact_first else 0
        if compact and not self.compact_first and self.start < max_start:
            limit = min(limit, self._middle_size)
        group = self.manuscripts[self.start].group if self.manuscripts else ""
        if compact:
            title = "원고" + (" · " + group if group else "")
            if framed:
                plane.put(group_row, 0, "├" + "─" * (plane.width - 2) + "┤", ink="line")
                title += " "
            plane.put(group_row, left, title, width, ink="muted", bold=True)
        else:
            plane.put(group_row, 2, "원고", width - 1, ink="muted", bold=True)
            plane.put(group_row + 1, 2, group, width - 1, ink="muted")
        self.scroll_area = (left, group_row, left + width - 1, first + limit)
        end = self.start
        for y in range(first, first + limit):
            if end >= len(self.manuscripts):
                break
            doc = self.manuscripts[end]
            if group != doc.group:
                # Keep the part heading with its first visible document.
                if y + 1 == first + limit:
                    break
                plane.put(y, left, doc.group, width, ink="muted")
                group = doc.group
                continue
            self._row(plane, doc, y, left, width, active=active, dirty=dirty,
                      navigating=navigating, hover=hover, pressed=pressed)
            end += 1
        self.end = end
        if not self.manuscripts:
            plane.put(first, 2, "원고 없음", width - 1, ink="muted")
        prev = self.start > 0 or compact and not self.compact_first
        more = end < len(self.manuscripts)
        row = bottom if compact else first + limit + 1
        if prev and more and compact:
            if width >= 32:
                previous_width = min(19, (width + 2) // 2)
                next_x = left + previous_width + 2
                plane.button(left, row - 1, previous_width, 1, "이전", "PgUp", "documents-prev", bounds=True)
                plane.button(next_x, row - 1, left + width - next_x, 1, "다음", "PgDn", "documents-next", bounds=True)
            else:
                plane.button(left, row - 2, width, 1, "이전", "PgUp", "documents-prev", bounds=True)
                plane.button(left, row - 1, width, 1, "다음", "PgDn", "documents-next", bounds=True)
            plane.button(left, row, width, 1, "뒤로", "Esc", "documents-back", bounds=True)
        elif prev and more:
            plane.button(left, row, width, 1, "이전 페이지", "PgUp", "documents-prev", pad=1)
            plane.button(1, row + 1, width, 1, "다음 페이지", "PgDn", "documents-next")
        elif prev or more:
            name, key, target = ("이전 페이지", "PgUp", "documents-prev") if prev else ("다음 페이지", "PgDn", "documents-next")
            plane.button(left, row, width, 1 if compact else 2, name, key, target, bounds=compact)
        if not compact:
            if self.manuscripts:
                plane.put(row + 2, 2, f"{self.start + 1}–{end} / 원고 {len(self.manuscripts)}개", width - 1, ink="muted")
            if navigating:
                plane.button(1, height - (5 if height >= 28 else 4), width, 3 if height >= 28 else 2,
                             "뒤로", "Esc", "documents-back")
            elif dirty:
                plane.put(height - 4, 2, "~ 수정된 초안", width - 1, ink="warning")
