import argparse
import json
import sys
from pathlib import Path

from .inputs import InputError, read_inputs
from .reconciliation import Outcome, reconcile
from .report import build_report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile source positions with independently reported totals."
    )
    parser.add_argument("positions", type=Path, help="Positions CSV")
    parser.add_argument("reported_totals", type=Path, help="Reported totals CSV")
    args = parser.parse_args()

    try:
        inputs = read_inputs(args.positions, args.reported_totals)
    except InputError as exc:
        print(f"spuer: {exc}", file=sys.stderr)
        return 2

    groups = reconcile(inputs)
    report = json.dumps(build_report(inputs, groups), indent=2, sort_keys=True)
    sys.stdout.buffer.write((report + "\n").encode("utf-8"))
    return int(any(group.status != Outcome.MATCHED for group in groups))


if __name__ == "__main__":
    sys.exit(main())
