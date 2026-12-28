"""Native advisory read contracts and host evidence. Launch requires a verified boundary."""

from ._invocation import NativeReadInvocation, NativeReadReceipt, NativeReadRequest
from ._snapshot import (
    MAX_VIRTUAL_SOURCE_COUNT,
    NativeReadRevisionMismatch,
    NativeReadSource,
    NativeReadSourceProof,
    NativeReadSourceReader,
    NativeVirtualSnapshot,
)

__all__ = [
    "AntigravityAcpAdviceResult",
    "AntigravityAcpError",
    "AntigravityNativeReadStream",
    "CodexNativeAdviceResult",
    "CodexNativeAdviceThread",
    "CodexNativeReviewSchemaError",
    "CodexNativeReadStream",
    "NativeReadInvocation",
    "NativeReadReceipt",
    "NativeReadRequest",
    "NativeReadRevisionMismatch",
    "NativeReadSource",
    "NativeReadSourceProof",
    "NativeReadSourceReader",
    "NativeVirtualSnapshot",
    "MAX_VIRTUAL_SOURCE_COUNT",
    "run_antigravity_acp_advice",
    "run_codex_native_advice",
]


def __getattr__(name: str) -> object:
    """Keep existing vendor exports without loading unrelated implementations."""
    if name in ("AntigravityAcpAdviceResult", "AntigravityAcpError", "run_antigravity_acp_advice"):
        from ._antigravity_acp import AntigravityAcpAdviceResult, AntigravityAcpError, run_antigravity_acp_advice

        return {
            "AntigravityAcpAdviceResult": AntigravityAcpAdviceResult,
            "AntigravityAcpError": AntigravityAcpError,
            "run_antigravity_acp_advice": run_antigravity_acp_advice,
        }[name]
    if name == "AntigravityNativeReadStream":
        from ._antigravity import AntigravityNativeReadStream

        return AntigravityNativeReadStream
    if name == "CodexNativeReadStream":
        from ._codex import CodexNativeReadStream

        return CodexNativeReadStream
    if name in (
        "CodexNativeAdviceResult", "CodexNativeAdviceThread",
        "CodexNativeReviewSchemaError", "run_codex_native_advice",
    ):
        from ._codex_app_server import (
            CodexNativeAdviceResult, CodexNativeAdviceThread,
            CodexNativeReviewSchemaError, run_codex_native_advice,
        )

        return {
            "CodexNativeAdviceResult": CodexNativeAdviceResult,
            "CodexNativeAdviceThread": CodexNativeAdviceThread,
            "CodexNativeReviewSchemaError": CodexNativeReviewSchemaError,
            "run_codex_native_advice": run_codex_native_advice,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
