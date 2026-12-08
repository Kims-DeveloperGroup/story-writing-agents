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


def load_appearance(path: Path) -> MenuTheme | None:
    """Default a missing preference to Light and report unusable preferences to the caller."""
    def open_preference(filename: str, flags: int) -> int:
        return os.open(filename, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    try:
        with open(path, "rb", opener=open_preference) as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                match stream.read(8):
                    case b"light\n":
                        return MenuTheme.LIGHT
                    case b"dark\n":
                        return MenuTheme.DARK
    except FileNotFoundError:
        return MenuTheme.LIGHT
    except OSError:
        pass
    return None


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
