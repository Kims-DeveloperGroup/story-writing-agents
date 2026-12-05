"""Bounded native-read evidence encoding and JSONL framing."""

from __future__ import annotations

import json

_ARMOR_PREFIX = b"STORY-READ-V1 "


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field in native read evidence")
        result[key] = value
    return result


def _invalid_constant(value: str) -> object:
    raise ValueError("invalid JSON number in native read evidence")


def decode_evidence_line(line: bytes, maximum_bytes: int) -> dict[str, object]:
    if type(line) is not bytes or not line.endswith(b"\n") or len(line) > maximum_bytes:
        raise ValueError("invalid native read evidence line")
    try:
        event = json.loads(
            line.decode("utf-8", errors="strict"),
            object_pairs_hook=_unique_object,
            parse_constant=_invalid_constant,
        )
    except RecursionError as error:
        raise ValueError("nested native read evidence") from error
    if type(event) is not dict:
        raise ValueError("expected a native read evidence object")
    return event


def armor_frame(frame: bytes) -> bytes:
    readable = json.dumps(frame.decode("utf-8"), ensure_ascii=False).encode("utf-8")
    return _ARMOR_PREFIX + readable + b"\n"


def unarmor_frame(output: bytes) -> bytes:
    if not output.startswith(_ARMOR_PREFIX) or not output.endswith(b"\n"):
        raise ValueError("invalid native read output frame")
    encoded = output[:-2] if output.endswith(b"\r\n") else output[:-1]
    payload = encoded[len(_ARMOR_PREFIX):]
    if not payload.startswith(b'"'):
        raise ValueError("invalid native read output value")
    value = json.loads(payload.decode("utf-8"))
    if type(value) is not str:
        raise ValueError("invalid native read output value")
    frame = value.encode("utf-8")
    if armor_frame(frame) != encoded + b"\n":
        raise ValueError("noncanonical native read output frame")
    return frame
