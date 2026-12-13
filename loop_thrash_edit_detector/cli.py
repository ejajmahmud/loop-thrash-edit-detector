"""CLI entrypoint for Loop Thrash Edit Detector."""
import argparse
import json
import sys
from typing import List, Optional

from .core import DetectorConfig, LoopThrashDetector, TraceEvent


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="loop-thrash-edit-detector",
        description="Analyze coding-agent edit/command traces for thrashing loops.",
    )
    parser.add_argument("--trace", required=True, help="JSON list of TraceEvent dicts or '-'")
    parser.add_argument("--repeat-fail-threshold", type=int, default=3)
    parser.add_argument("--zero-delta-threshold", type=int, default=2)
    parser.add_argument("--max-edits-per-file", type=int, default=6)
    args = parser.parse_args(argv)

    try:
        if args.trace == "-":
            raw = json.load(sys.stdin)
        else:
            with open(args.trace, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        if not isinstance(raw, list):
            raise ValueError("Trace JSON must be a list of event objects")

        cfg = DetectorConfig(
            repeat_fail_threshold=args.repeat_fail_threshold,
            zero_delta_threshold=args.zero_delta_threshold,
            max_edits_per_file_without_green=args.max_edits_per_file,
        )
        detector = LoopThrashDetector(cfg)
        for idx, item in enumerate(raw, start=1):
            item_copy = dict(item)
            item_copy.setdefault("step", idx)
            detector.record_event(TraceEvent(**item_copy))

        report = detector.evaluate()
        print(json.dumps(report.to_dict(), indent=2))
        return 2 if report.thrashing else 0
    except (OSError, TypeError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
