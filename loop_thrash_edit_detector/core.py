"""Core coding-agent loop thrash detection and escalation recommendations."""
import hashlib
import re
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterable, List, Optional, Tuple


LINE_NUM_RE = re.compile(r"\b\d+\b")
WS_RE = re.compile(r"\s+")


class ThrashKind(str, Enum):
    HASH_OSCILLATION = "hash_oscillation"
    ZERO_DELTA_EDIT = "zero_delta_edit"
    REPEATED_FAILING_COMMAND = "repeated_failing_command"
    EDIT_BUDGET_EXHAUSTED = "edit_budget_exhausted"


class Severity(str, Enum):
    NONE = "none"
    WARN = "warn"
    ESCALATE = "escalate"
    ABORT = "abort"


class EscalationAction(str, Enum):
    CONTINUE = "continue"
    SWITCH_STRATEGY = "switch_strategy"
    ROLLBACK_TO_LAST_GREEN = "rollback_to_last_green"
    REQUEST_HUMAN_REVIEW = "request_human_review"
    STOP_AGENT_LOOP = "stop_agent_loop"


@dataclass(frozen=True)
class TraceEvent:
    """Single coding-agent action event (edit or command)."""

    kind: str  # "edit" or "command"
    step: int
    file_path: Optional[str] = None
    content_hash: Optional[str] = None
    lines_changed: int = 0
    command: Optional[str] = None
    exit_code: Optional[int] = None
    error_text: str = ""


@dataclass(frozen=True)
class DetectorConfig:
    """Thresholds controlling thrash detection sensitivity."""

    repeat_fail_threshold: int = 3
    zero_delta_threshold: int = 2
    max_edits_per_file_without_green: int = 6
    oscillation_window: int = 8


@dataclass(frozen=True)
class ThrashSignal:
    """Single detected thrashing signal."""

    kind: ThrashKind
    severity: Severity
    target: str
    step: int
    detail: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "kind": self.kind.value,
            "severity": self.severity.value,
            "target": self.target,
            "step": self.step,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ThrashReport:
    """Aggregated thrash evaluation and escalation recommendation."""

    thrashing: bool
    severity: Severity
    recommended_action: EscalationAction
    last_green_step: Optional[int]
    signals: Tuple[ThrashSignal, ...]
    summary: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "thrashing": self.thrashing,
            "severity": self.severity.value,
            "recommended_action": self.recommended_action.value,
            "last_green_step": self.last_green_step,
            "signal_count": len(self.signals),
            "signals": [s.to_dict() for s in self.signals],
            "summary": self.summary,
        }


def normalize_error_signature(error_text: str) -> str:
    """Normalize volatile line numbers/whitespace in stderr for failure matching."""
    cleaned = WS_RE.sub(" ", error_text.strip().lower())
    cleaned = LINE_NUM_RE.sub("#", cleaned)
    return hashlib.sha256(cleaned[:512].encode("utf-8")).hexdigest()[:16]


class LoopThrashDetector:
    """Detects oscillating edits, zero-delta churn, and repeated failing test runs."""

    def __init__(self, config: Optional[DetectorConfig] = None) -> None:
        self.config = config or DetectorConfig()
        self._events: List[TraceEvent] = []

    def record_event(self, event: TraceEvent) -> None:
        if event.kind not in {"edit", "command"}:
            raise ValueError(f"Unsupported event kind: {event.kind}")
        self._events.append(event)

    def record_edit(
        self,
        file_path: str,
        content_hash: str,
        lines_changed: int = 0,
        step: Optional[int] = None,
    ) -> None:
        s = step if step is not None else len(self._events) + 1
        self.record_event(
            TraceEvent(
                kind="edit",
                step=s,
                file_path=file_path,
                content_hash=content_hash,
                lines_changed=lines_changed,
            )
        )

    def record_command(
        self,
        command: str,
        exit_code: int,
        error_text: str = "",
        step: Optional[int] = None,
    ) -> None:
        s = step if step is not None else len(self._events) + 1
        self.record_event(
            TraceEvent(
                kind="command",
                step=s,
                command=command,
                exit_code=exit_code,
                error_text=error_text,
            )
        )

    def evaluate(self) -> ThrashReport:
        signals: List[ThrashSignal] = []
        file_hashes: Dict[str, List[Tuple[int, str]]] = {}
        edits_since_green: Dict[str, int] = {}
        zero_delta_streak: Dict[str, int] = {}
        last_green_step: Optional[int] = None
        fail_streak: Dict[Tuple[str, str], int] = {}

        for ev in self._events:
            if ev.kind == "edit" and ev.file_path and ev.content_hash:
                hist = file_hashes.setdefault(ev.file_path, [])
                prev_hash = hist[-1][1] if hist else None

                # Zero-delta check
                if ev.lines_changed == 0 or ev.content_hash == prev_hash:
                    zero_delta_streak[ev.file_path] = zero_delta_streak.get(ev.file_path, 0) + 1
                    if zero_delta_streak[ev.file_path] >= self.config.zero_delta_threshold:
                        signals.append(
                            ThrashSignal(
                                ThrashKind.ZERO_DELTA_EDIT,
                                Severity.WARN,
                                ev.file_path,
                                ev.step,
                                f"File '{ev.file_path}' received {zero_delta_streak[ev.file_path]} consecutive zero-delta edits",
                            )
                        )
                else:
                    zero_delta_streak[ev.file_path] = 0

                # Oscillation check (A -> B -> A or cycle within window)
                recent = [h for _, h in hist[-self.config.oscillation_window :]]
                if ev.content_hash != prev_hash and ev.content_hash in recent:
                    signals.append(
                        ThrashSignal(
                            ThrashKind.HASH_OSCILLATION,
                            Severity.ESCALATE,
                            ev.file_path,
                            ev.step,
                            f"File '{ev.file_path}' reverted to prior state hash '{ev.content_hash[:12]}'",
                        )
                    )

                hist.append((ev.step, ev.content_hash))
                edits_since_green[ev.file_path] = edits_since_green.get(ev.file_path, 0) + 1
                if edits_since_green[ev.file_path] >= self.config.max_edits_per_file_without_green:
                    signals.append(
                        ThrashSignal(
                            ThrashKind.EDIT_BUDGET_EXHAUSTED,
                            Severity.ESCALATE,
                            ev.file_path,
                            ev.step,
                            f"File '{ev.file_path}' edited {edits_since_green[ev.file_path]} times without a passing test",
                        )
                    )

            elif ev.kind == "command" and ev.command is not None:
                norm_cmd = WS_RE.sub(" ", ev.command.strip())
                if ev.exit_code == 0:
                    last_green_step = ev.step
                    edits_since_green.clear()
                    fail_streak.clear()
                else:
                    sig = normalize_error_signature(ev.error_text)
                    key = (norm_cmd, sig)
                    fail_streak[key] = fail_streak.get(key, 0) + 1
                    if fail_streak[key] >= self.config.repeat_fail_threshold:
                        sev = (
                            Severity.ABORT
                            if fail_streak[key] >= self.config.repeat_fail_threshold + 1
                            else Severity.ESCALATE
                        )
                        signals.append(
                            ThrashSignal(
                                ThrashKind.REPEATED_FAILING_COMMAND,
                                sev,
                                norm_cmd,
                                ev.step,
                                f"Command '{norm_cmd}' failed {fail_streak[key]}x with identical signature {sig}",
                            )
                        )

        if not signals:
            return ThrashReport(
                thrashing=False,
                severity=Severity.NONE,
                recommended_action=EscalationAction.CONTINUE,
                last_green_step=last_green_step,
                signals=(),
                summary="Agent trace is healthy with no thrashing loops detected.",
            )

        sev_rank = {Severity.NONE: 0, Severity.WARN: 1, Severity.ESCALATE: 2, Severity.ABORT: 3}
        max_sev = max((s.severity for s in signals), key=lambda s: sev_rank[s])
        kinds = {s.kind for s in signals}

        if max_sev == Severity.ABORT:
            action = EscalationAction.STOP_AGENT_LOOP
        elif ThrashKind.HASH_OSCILLATION in kinds:
            action = (
                EscalationAction.ROLLBACK_TO_LAST_GREEN
                if last_green_step is not None
                else EscalationAction.REQUEST_HUMAN_REVIEW
            )
        elif max_sev == Severity.ESCALATE:
            action = EscalationAction.SWITCH_STRATEGY
        else:
            action = EscalationAction.SWITCH_STRATEGY

        return ThrashReport(
            thrashing=True,
            severity=max_sev,
            recommended_action=action,
            last_green_step=last_green_step,
            signals=tuple(signals),
            summary=f"Detected {len(signals)} thrashing signal(s); recommend {action.value}.",
        )
