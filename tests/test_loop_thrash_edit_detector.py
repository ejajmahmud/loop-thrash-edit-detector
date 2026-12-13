"""Unit tests for loop_thrash_edit_detector."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from loop_thrash_edit_detector import (
    DetectorConfig,
    EscalationAction,
    LoopThrashDetector,
    Severity,
    ThrashKind,
)
from loop_thrash_edit_detector.cli import main


class TestLoopThrashEditDetector(unittest.TestCase):
    def test_healthy_progress_trace(self) -> None:
        det = LoopThrashDetector()
        det.record_edit("app.py", "hash_1", lines_changed=10)
        det.record_command("pytest -q", exit_code=1, error_text="1 failed")
        det.record_edit("app.py", "hash_2", lines_changed=4)
        det.record_command("pytest -q", exit_code=0)
        rep = det.evaluate()
        self.assertFalse(rep.thrashing)
        self.assertEqual(rep.recommended_action, EscalationAction.CONTINUE)
        self.assertEqual(rep.last_green_step, 4)

    def test_detects_aba_hash_oscillation_and_recommends_rollback(self) -> None:
        det = LoopThrashDetector()
        det.record_command("pytest -q", exit_code=0, step=1)
        det.record_edit("core.py", "hash_A", lines_changed=5, step=2)
        det.record_edit("core.py", "hash_B", lines_changed=5, step=3)
        det.record_edit("core.py", "hash_A", lines_changed=5, step=4)
        rep = det.evaluate()
        self.assertTrue(rep.thrashing)
        self.assertEqual(rep.severity, Severity.ESCALATE)
        self.assertEqual(rep.recommended_action, EscalationAction.ROLLBACK_TO_LAST_GREEN)
        self.assertIn(ThrashKind.HASH_OSCILLATION, {s.kind for s in rep.signals})

    def test_detects_repeated_identical_failing_command_and_aborts(self) -> None:
        det = LoopThrashDetector(DetectorConfig(repeat_fail_threshold=3))
        for i in range(4):
            det.record_command(
                "pytest tests/test_auth.py",
                exit_code=1,
                error_text=f"AssertionError at line {10 + i}",
            )
        rep = det.evaluate()
        self.assertTrue(rep.thrashing)
        self.assertEqual(rep.severity, Severity.ABORT)
        self.assertEqual(rep.recommended_action, EscalationAction.STOP_AGENT_LOOP)
        self.assertIn(ThrashKind.REPEATED_FAILING_COMMAND, {s.kind for s in rep.signals})

    def test_detects_zero_delta_edits_and_edit_budget_exhaustion(self) -> None:
        det = LoopThrashDetector(
            DetectorConfig(zero_delta_threshold=2, max_edits_per_file_without_green=4)
        )
        det.record_edit("x.py", "h1", lines_changed=0)
        det.record_edit("x.py", "h1", lines_changed=0)
        det.record_edit("x.py", "h2", lines_changed=3)
        det.record_edit("x.py", "h3", lines_changed=2)
        rep = det.evaluate()
        kinds = {s.kind for s in rep.signals}
        self.assertIn(ThrashKind.ZERO_DELTA_EDIT, kinds)
        self.assertIn(ThrashKind.EDIT_BUDGET_EXHAUSTED, kinds)

    def test_cli_end_to_end(self) -> None:
        trace = [
            {"kind": "edit", "file_path": "a.py", "content_hash": "h1", "lines_changed": 3},
            {"kind": "edit", "file_path": "a.py", "content_hash": "h2", "lines_changed": 3},
            {"kind": "edit", "file_path": "a.py", "content_hash": "h1", "lines_changed": 3},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tpath = os.path.join(tmp, "trace.json")
            with open(tpath, "w", encoding="utf-8") as fh:
                json.dump(trace, fh)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--trace", tpath])
            self.assertEqual(rc, 2)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["thrashing"])

            err = io.StringIO()
            with redirect_stderr(err):
                rc_err = main(["--trace", os.path.join(tmp, "missing.json")])
            self.assertEqual(rc_err, 1)


if __name__ == "__main__":
    unittest.main()
