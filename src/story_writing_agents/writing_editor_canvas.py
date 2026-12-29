"""Cell geometry, paint and pointer bounds for the native writing editor."""

from __future__ import annotations

import os
from functools import lru_cache
from itertools import groupby

from terminal_text_input import editor_display_width, input_text_units

from .interactive_terminal import MenuTheme, sanitize_terminal_text


def cells(text: str) -> int:
    return editor_display_width(text, joined_emoji=False)


def clean(text: str) -> str:
    return sanitize_terminal_text(text).replace("\n", " ")


def clip(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if cells(text) <= width:
        return text
    end = used = 0
    for unit in input_text_units(text):
        used += cells(text[unit.start:unit.end])
        if used >= width:
            break
        end = unit.end
    return text[:end] + "…"


def clip_excerpt(text: str, width: int) -> str:
    """End a clipped prose preview at an English word boundary when one fits."""
    value = clip(text, width)
    if value == text or not value:
        return value
    prefix = value[:-1]
    if prefix and prefix[-1].isascii() and prefix[-1].isalnum():
        following = text[len(prefix):len(prefix) + 1]
        if following.isascii() and following.isalnum():
            words = prefix.rsplit(maxsplit=1)
            if len(words) == 2:
                prefix = words[0]
    return prefix.rstrip() + "…"


# Each semantic color carries its WebKit RGB and a 256-color terminal equivalent.
_COLORS = {
    MenuTheme.LIGHT: {
        "paper": ("fcfdff", 231), "surface": ("f4f7fc", 255), "side": ("eef3fa", 254),
        "ink": ("142136", 17), "muted": ("435674", 60), "subtle": ("526580", 60), "usage": ("526580", 242),
        "line": ("95a1b4", 109), "edge": ("718199", 66), "divider": ("8d9aad", 103),
        "accent": ("1852cc", 26), "accentSoft": ("e5eeff", 189),
        "white": ("ffffff", 231), "success": ("09644e", 23), "successSoft": ("e1f4ed", 194),
        "warning": ("5b388d", 60), "warningSoft": ("f0eafe", 225),
    },
    MenuTheme.DARK: {
        "paper": ("111821", 233), "surface": ("171f29", 235), "side": ("151d27", 234),
        "ink": ("e6eef8", 255), "muted": ("a8b8cb", 250), "subtle": ("92a5bd", 247), "usage": ("92a5bd", 247),
        "line": ("616e7d", 60), "edge": ("818e9f", 103), "divider": ("6b7887", 66),
        "accent": ("69dbee", 81), "accentSoft": ("183544", 24),
        "white": ("0b1820", 16), "success": ("76e0ad", 115), "successSoft": ("19342e", 22),
        "warning": ("f5c779", 222), "warningSoft": ("392d20", 236),
    },
}


@lru_cache(maxsize=192)
def _sequence(theme: MenuTheme, rgb: bool, ink: str, surface: str, bold: bool) -> str:
    color = _COLORS[theme]
    fields = ["1" if bold else "22"]
    for kind, name in ((38, ink), (48, surface)):
        value, index = color[name]
        if rgb:
            r, g, b = bytes.fromhex(value)
            fields.append(f"{kind};2;{r};{g};{b}")
        else:
            fields.append(f"{kind};5;{index}")
    return "\x1b[" + ";".join(fields) + "m"


class EditorCanvas:
    """One acknowledged screen and the half-open, one-based hit ranges painted into it."""

    def __init__(self, width: int, height: int, theme: MenuTheme, color: bool) -> None:
        self.width, self.height = width, height
        self.theme, self.color = theme, color
        self.rgb = os.environ.get("COLORTERM", "").lower() in {"truecolor", "24bit"}
        self.rows = [[(" ", "ink", "paper", False)] * width for _ in range(height)]
        self.hits: dict[int, list[tuple[int, int, str]]] = {}

    def resized(self, width: int, height: int, theme: MenuTheme, color: bool) -> EditorCanvas:
        """Copy visible cells for an overlay without transferring hit targets."""
        result = EditorCanvas(width, height, theme, color)
        for row, old in zip(result.rows, self.rows):
            end = min(width, len(old))
            while 0 < end < len(old) and not old[end][0]:
                end -= 1
            row[:end] = old[:end]
        return result

    def hit(self, row: int, x: int, width: int, identity: str) -> None:
        end = min(self.width, x + width)
        if 0 <= row < self.height and 0 <= x < end:
            self.hits.setdefault(row + 1, []).append((x + 1, end + 1, identity))

    def fill(self, x: int, y: int, w: int, h: int, surface: str) -> None:
        end = min(self.width, x + w)
        for row in range(max(0, y), min(y + h, self.height)):
            line = self.rows[row]
            start = max(0, x)
            if start >= end:
                continue
            # Clear both halves of a glyph cut by an overlay, keeping the
            # underlying surface on any uncovered cells beside it.
            first = start
            while first > 0 and not line[first][0]:
                first -= 1
            after = end
            while after < self.width and not line[after][0]:
                after += 1
            for col in (*range(first, start), *range(end, after)):
                line[col] = (" ", *line[col][1:])
            line[start:end] = [(" ", "ink", surface, False)] * (end - start)

    def put(
        self, row: int, x: int, text: str, limit: int | None = None, *,
        ink: str = "ink", surface: str | None = None, bold: bool = False,
    ) -> None:
        if not (0 <= x < self.width and 0 <= row < self.height):
            return
        length = min(self.width - x, limit if limit is not None else self.width)
        value = clip(text, length)
        line = self.rows[row]
        if value.isascii():
            for char in value:
                line[x] = (char, ink, surface or line[x][2], bold)
                x += 1
            return
        for unit in input_text_units(value):
            part = value[unit.start:unit.end]
            w = cells(part)
            if not w:
                if x:
                    prev = x - 1
                    while prev and not line[prev][0]:
                        prev -= 1
                    left, fg, bg, weight = line[prev]
                    line[prev] = (left + part, fg, bg, weight)
                continue
            if x + w > self.width:
                break
            bg = surface or line[x][2]
            line[x:x + w] = [(part, ink, bg, bold)] + [("", ink, bg, bold)] * (w - 1)
            x += w

    def button(
        self, x: int, y: int, w: int, h: int, label: str, key: str, identity: str, *,
        pad: int = 2, bounds: bool = False, state: str = "", surface: str = "paper",
        ink: str = "ink", key_ink: str = "accent", bold: bool = False,
    ) -> None:
        w = min(w, self.width - x)
        badge = f"<{key}>"
        if min(w, h) < 1 or x < 0:
            return
        if w < 2 * pad + cells(label) + len(badge) + 1:
            pad = min(pad, 1)
        if w < 2 * pad + len(badge) + 2:
            return
        bg = "accent" if state == "!" else "accentSoft" if state else surface
        self.fill(x, y, w, h, bg)
        for row in range(y, y + h):
            self.hit(row, x, w, identity)
        row = y + (h - 1) // 2
        key_x = x + w - pad - len(badge)
        self.put(row, x + pad, label, key_x - x - pad - 1, ink="white" if state == "!" else ink,
                 bold=bold or bool(state))
        self.put(row, key_x, badge, ink="white" if state == "!" else key_ink, bold=bold)
        if bounds:
            self.put(row, x, "[")
            self.put(row, x + w - 1, "]")
        if state:
            self.put(row, x - 1 if bounds or not pad else x, state, ink="white" if state == "!" else "accent",
                     surface=bg, bold=True)

    def render(self) -> str:
        if not self.color:
            return "\n".join("".join(cell[0] for cell in row).rstrip() for row in self.rows)
        output = []
        for row in self.rows:
            parts = []
            for style, group in groupby(row, key=lambda cell: cell[1:]):
                parts.append(_sequence(self.theme, self.rgb, *style))
                parts.extend(cell[0] for cell in group)
            output.append("".join(parts) + "\x1b[0m")
        return "\n".join(output)
