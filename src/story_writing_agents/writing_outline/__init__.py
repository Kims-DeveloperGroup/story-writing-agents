"""Overall outline help without editor, provider, or file-write ownership."""

from ._document import Destination, OutlinePreset, OutlineStructure, declared_outline_preset, inspect_outline
from ._help import (
    OutlineAnswer,
    OutlineAssessment,
    OutlineEdit,
    OutlineGuidance,
    OutlineHelp,
    OutlinePresetSuggestion,
    OutlineView,
)
from ._plot import (
    OutlineBusy,
    OutlineError,
    OutlinePhase,
    OutlineProvider,
    OutlineRequest,
    OutlineStale,
    OutlineUnavailable,
)

__all__ = [
    "Destination",
    "OutlineAnswer",
    "OutlineAssessment",
    "OutlineBusy",
    "OutlineEdit",
    "OutlineError",
    "OutlineGuidance",
    "OutlineHelp",
    "OutlinePhase",
    "OutlinePreset",
    "OutlinePresetSuggestion",
    "OutlineProvider",
    "OutlineRequest",
    "OutlineStale",
    "OutlineStructure",
    "OutlineUnavailable",
    "OutlineView",
    "declared_outline_preset",
    "inspect_outline",
]
