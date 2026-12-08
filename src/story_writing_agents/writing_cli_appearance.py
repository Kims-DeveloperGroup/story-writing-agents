"""Load and atomically store the local writing menu's appearance choice."""

import os
import stat
import tempfile
from pathlib import Path

from .interactive_terminal import MenuTheme


def appearance_path() -> Path:
    configured = os.environ.get("XDG_CONFIG_HOME")
    root = Path(configured) if configured else Path.home() / ".config"
    if not root.is_absolute():
        root = Path.home() / ".config"
    return root / "story-writing-agents" / "appearance"


def load_appearance(path: Path) -> MenuTheme:
    """Use Light when the local preference is missing, invalid, or unreadable."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and stream.read(8) == b"dark\n":
                return MenuTheme.DARK
    except OSError:
        pass
    return MenuTheme.LIGHT


def save_appearance(path: Path, theme: MenuTheme) -> None:
    """Leave the previous preference in place if the new value cannot be saved."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".appearance-", delete=False) as stream:
            pending = Path(stream.name)
            stream.write(f"{theme.value}\n".encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
