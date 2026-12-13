"""Loop Thrash Edit Detector: coding-agent cycle, repeat-fail & zero-delta detector."""
from .core import (
    DetectorConfig,
    EscalationAction,
    LoopThrashDetector,
    Severity,
    ThrashKind,
    ThrashReport,
    ThrashSignal,
    TraceEvent,
    normalize_error_signature,
)

__version__ = "0.1.0"
__all__ = [
    "DetectorConfig",
    "EscalationAction",
    "LoopThrashDetector",
    "Severity",
    "ThrashKind",
    "ThrashReport",
    "ThrashSignal",
    "TraceEvent",
    "normalize_error_signature",
]
