#!/bin/sh
# Run inside the linked delivery worktree with its absolute path as the argument.
set -eu
target=$(cd "${1:?provide the delivery worktree path}" && pwd -P)
cd "$target"
test "$(git rev-parse --show-toplevel)" = "$target"
# A primary checkout stores its Git directory and common directory together.
test "$(git rev-parse --absolute-git-dir)" != "$(git rev-parse --path-format=absolute --git-common-dir)"
test -f uv.lock
test ! -L .venv
if test -e .venv; then
    test -f .venv/pyvenv.cfg
    test -x .venv/bin/python
    test ! -L .venv/bin
    .venv/bin/python -I -c 'from pathlib import Path; import sys; assert Path(sys.prefix).resolve() == Path(".venv").resolve()'
fi
unset PYTHONPATH VIRTUAL_ENV
export UV_PROJECT_ENVIRONMENT="$target/.venv"
uv sync --locked
# The project declares scripts but has no build-system table.
uv pip install --python "$target/.venv/bin/python" --no-build-isolation --no-deps --editable "$target"
.venv/bin/python -I -c '
from pathlib import Path
import sys
import story_writing_agents
root = Path.cwd()
assert Path(sys.prefix).resolve() == root / ".venv"
assert Path(story_writing_agents.__file__).resolve().parent == root / "src/story_writing_agents"
'
"$target/.venv/bin/story" --help >/dev/null
