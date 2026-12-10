import argparse
import sys
from pathlib import Path

from .inputs import InputError, read_inputs
from .reconciliation import Outcome, reconcile
from .report import build_report, write_report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile source positions with independently reported totals."
    )
    parser.add_argument("positions", type=Path, help="Positions CSV")
    parser.add_argument("reported_totals", type=Path, help="Reported totals CSV")
    parser.add_argument(
        "--save", action="store_true", help="Save the run in PostgreSQL"
    )
    args = parser.parse_args()

    try:
        inputs = read_inputs(args.positions, args.reported_totals)
    except InputError as exc:
        print(f"spuer: {exc}", file=sys.stderr)
        return 2

    groups = reconcile(inputs)
    report = build_report(inputs, groups)
    run_id = None
    if args.save:
        from .history import HistoryError, save_run

        try:
            run_id = save_run(report)
        except HistoryError as exc:
            print(f"spuer: {exc}", file=sys.stderr)
            return 3

    output_status = write_report(report, saved_run_id=run_id)
    if output_status:
        return output_status
    if run_id is not None:
        print(f"spuer: saved run {run_id}", file=sys.stderr)

    return int(any(group.status != Outcome.MATCHED for group in groups))


if __name__ == "__main__":
    sys.exit(main())
