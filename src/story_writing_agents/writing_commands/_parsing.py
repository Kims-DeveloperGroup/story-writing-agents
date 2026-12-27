"""Pure CLI and editor command argument adapters."""

from __future__ import annotations

from argparse import ArgumentParser
from collections.abc import Mapping, Sequence
import re

from ..document_modes import AuthoringTarget
from ..writing_artifacts import MAX_REFERENCE_COUNT, ArtifactLineRange, ArtifactReference
from ._contracts import COMMAND_ARGUMENTS, WritingArguments


_MODE_NAMES = {mode.name.lower(): mode for mode in AuthoringTarget}
_RANGE = re.compile(r"(.+)#L([1-9][0-9]*)-L([1-9][0-9]*)")
_ARGV = {
    "open_document": ("mode", "path?"),
    "create_manuscript": ("path",),
    "save_document": ("path", "buffer", "--expected_sha256"),
    "rename_manuscript": ("path", "new_path", "expected_sha256"),
    "delete_manuscript": ("path", "expected_sha256", "--confirmed"),
    "ask_specialist": ("agent_id", "question", "--mode", "--sources"),
    "ask_text_specialist": ("agent_id", "question", "--no-sources"),
    "review_document": ("agent_id", "target", "expected_sha256", "--sources"),
    "commit_documents": ("preview_id",),
}


def decode_writing_arguments(name: str, values: Mapping[str, object]) -> WritingArguments:
    """Decode closed arguments; host/session identifiers are bound at dispatch."""

    if type(name) is not str or name not in COMMAND_ARGUMENTS or not isinstance(values, Mapping):
        raise ValueError("select a writing command and supply its arguments")
    arguments = dict(values)
    try:
        if "mode" in arguments and arguments["mode"] is not None:
            mode = arguments["mode"]
            if type(mode) is str and mode in _MODE_NAMES:
                mode = _MODE_NAMES[mode]
            arguments["mode"] = AuthoringTarget(mode)
        if "target" in arguments:
            arguments["target"] = _reference(arguments["target"])
        if "sources" in arguments:
            sources = arguments["sources"]
            if type(sources) not in (list, tuple) or len(sources) > MAX_REFERENCE_COUNT:
                raise ValueError(f"select up to {MAX_REFERENCE_COUNT} sources")
            arguments["sources"] = tuple(_reference(source) for source in sources)
        return COMMAND_ARGUMENTS[name](**arguments)
    except TypeError:
        raise ValueError(f"check the arguments for {name}") from None


class _CommandParser(ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def parse_writing_arguments(argv: Sequence[str]) -> WritingArguments:
    """Parse explicit v3 command tokens without terminal output or dispatch."""

    if isinstance(argv, str) or not argv or any(type(token) is not str for token in argv):
        raise ValueError("enter a writing command")
    name, *tokens = argv
    if name not in _ARGV:
        raise ValueError("select a writing command")
    parser = _CommandParser(prog=name, add_help=False, allow_abbrev=False)
    for spec in _ARGV[name]:
        if spec == "--no-sources":
            parser.add_argument(spec, action="store_true", required=True)
        elif spec in {"--sources", "--confirmed"}:
            action = "append" if spec == "--sources" else "store_true"
            parser.add_argument(spec, action=action, default=None)
        elif spec.endswith("?"):
            parser.add_argument(spec[:-1], nargs="?")
        else:
            parser.add_argument(spec)
    values = vars(parser.parse_args(tokens))
    if values.pop("no_sources", False):
        values["sources"] = ()
    elif values.get("sources") is None:
        values.pop("sources", None)
    return decode_writing_arguments(name, values)


def _reference(value: object) -> ArtifactReference:
    if type(value) is ArtifactReference:
        return value
    if type(value) is str:
        match = _RANGE.fullmatch(value)
        if match is not None:
            path, first, last = match.groups()
            return ArtifactReference(path, ArtifactLineRange(int(first), int(last)))
        return ArtifactReference(value)
    if isinstance(value, Mapping):
        if set(value) == {"path"}:
            return ArtifactReference(value["path"])
        if set(value) == {"path", "start", "end"}:
            return ArtifactReference(value["path"], ArtifactLineRange(value["start"], value["end"]))
    raise ValueError("select one saved path or an inclusive line range")
