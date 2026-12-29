"""Passive execution facts for one Story response, independent of its body."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite


_MAX_RESPONSE_TOKENS = (1 << 63) - 1


def _token(value: object, limit: int) -> str | None:
    if (type(value) is str and 0 < len(value) <= limit
            and value.isprintable() and not any(char.isspace() for char in value)):
        return value
    return None


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= _MAX_RESPONSE_TOKENS else None


@dataclass(frozen=True, slots=True)
class ResponseMetadata:
    model: str | None = None
    effort: str | None = None
    elapsed: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


def decode_response_metadata(value: object) -> ResponseMetadata | None:
    """Read a compact execution snapshot published in one complete outcome."""
    required = {"model", "effort", "elapsed"}
    if type(value) is not dict or not required <= value.keys() <= required | {"input_tokens", "output_tokens"}:
        return None
    model, effort, elapsed = value["model"], value["effort"], value["elapsed"]
    if (model is not None and _token(model, 160) is None) or (effort is not None and _token(effort, 48) is None):
        return None
    if elapsed is not None:
        if type(elapsed) not in (int, float) or elapsed < 0:
            return None
        try:
            if not isfinite(elapsed):
                return None
        except OverflowError:
            return None
    return ResponseMetadata(
        model, effort, elapsed, _count(value.get("input_tokens")), _count(value.get("output_tokens")),
    )


class ResponseObservations:
    """Reduce already scoped native observations without retaining response text."""

    def __init__(self, model: str | None, effort: str | None, *, provider: str | None = None) -> None:
        self._requested = ResponseMetadata(_token(model, 160), _token(effort, 48))
        self._provider = _token(provider, 160)
        self._thread: str | None = None
        self._call: str | None = None
        self._usage: tuple[int | None, int | None] | None = None
        self._submit = False
        self._turn: str | None = None
        self._model: str | None = None
        self._effort: str | None = None
        self._effort_in_turn = False
        self._reroute: tuple[str, str] | None = None

    def observe(self, kind: str, content: Mapping[str, object]) -> None:
        if kind == "response_usage":
            self._observe_usage(content)
            return
        if kind not in ("thread_configuration", "turn_submit_attempt", "turn_started", "model_rerouted"):
            return
        thread = _token(content.get("thread_id"), 160)
        if thread is None:
            return
        if thread != self._thread:
            if self._submit and kind not in ("turn_submit_attempt", "turn_started"):
                return
            self._thread = thread
            self._submit = False
            self._call = None
            self._usage = None
            self._turn = self._model = self._effort = None
            self._effort_in_turn = False
            self._reroute = None
        if kind == "turn_submit_attempt":
            self._submit = True
            self._call = _token(content.get("call_id"), 160)
            self._usage = None
            self._turn = None
            self._effort_in_turn = False
            self._reroute = None
        elif kind == "turn_started":
            self._submit = True
            turn = _token(content.get("turn_id"), 160)
            if self._turn != turn:
                self._usage = None
            self._turn = turn
        elif kind == "thread_configuration" and (
            content.get("source") in ("thread/start", "thread/settings/updated")
            or (content.get("source") in ("session/new", "session/set_config_option")
                and content.get("model_provider") == "antigravity")
        ):
            model = _token(content.get("model"), 160)
            if model is not None:
                self._model = model
            if "effort" in content:
                value = content["effort"]
                if value is None or (effort := _token(value, 48)) is not None:
                    self._effort = None if value is None else effort
                    self._effort_in_turn = self._submit and content.get("inherited") is not True
        elif kind == "model_rerouted" and content.get("source") == "model/rerouted":
            turn = _token(content.get("turn_id"), 160)
            model = _token(content.get("to_model"), 160)
            previous = _token(content.get("from_model"), 160)
            if turn is not None and model is not None and previous is not None and self._turn in (None, turn):
                self._reroute = turn, model

    def _observe_usage(self, content: Mapping[str, object]) -> None:
        if (
            self._provider is None or content.get("provider") != self._provider
            or self._call is None or content.get("call_id") != self._call
            or content.get("thread_id") != self._thread
            or "turn_id" not in content or content["turn_id"] != self._turn
        ):
            return
        inputs, outputs = _count(content.get("input_tokens")), _count(content.get("output_tokens"))
        if self._usage is not None:
            previous_input, previous_output = self._usage
            inputs = inputs if inputs == previous_input else None
            outputs = outputs if outputs == previous_output else None
        self._usage = inputs, outputs

    def finish(self, elapsed: float | None) -> ResponseMetadata:
        # A reroute may arrive in the same batch as the turn acknowledgement.
        model = self._model
        if self._turn is not None and self._reroute is not None and self._reroute[0] == self._turn:
            model = self._reroute[1]
        effort = self._effort or self._requested.effort
        if not self._effort_in_turn and self._requested.effort is not None:
            effort = self._requested.effort
        inputs, outputs = self._usage if self._usage is not None else (None, None)
        return ResponseMetadata(model or self._requested.model, effort, elapsed, inputs, outputs)


def elapsed_label(value: float | None) -> str:
    if value is None or not isfinite(value) or value < 0:
        return "미확인"
    if not value:
        return "0초"
    if value < 0.1:
        return "0.1초 미만"
    return f"{value:.1f}초"
