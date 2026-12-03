import json
import sys
from collections import Counter
from contextlib import suppress
from uuid import UUID

from .inputs import GROUP_FIELDS, Inputs
from .reconciliation import Group, Outcome


def _decimal_text(minor: int | None) -> str | None:
    if minor is None:
        return None
    sign = "-" if minor < 0 else ""
    whole, fraction = divmod(abs(minor), 100)
    return f"{sign}{whole}.{fraction:02d}"


def _group_payload(group: Group) -> dict[str, object]:
    fund_id, as_of, currency = group.key
    return {
        "fund_id": fund_id,
        "as_of": as_of,
        "currency": currency,
        "status": group.status.value,
        "calculated_total": _decimal_text(group.calculated_minor),
        "reported_total": _decimal_text(group.reported_minor),
        "difference": _decimal_text(group.difference_minor),
        "positions": [
            {"line": row.line, "position_id": row.position_id}
            for row in group.positions
        ],
        "reported_line": group.reported_line,
    }


def build_report(inputs: Inputs, groups: list[Group]) -> dict[str, object]:
    counts = Counter(group.status for group in groups)
    return {
        "schema_version": 1,
        "rules": {
            "id": "fund-position-total",
            "version": 1,
            "group_by": list(GROUP_FIELDS),
            "currency_scale": 2,
            "tolerance_minor": 0,
            "difference": "calculated_minus_reported",
        },
        "inputs": {
            "positions": {
                "sha256": inputs.positions_sha256,
                "rows": len(inputs.positions),
            },
            "reported_totals": {
                "sha256": inputs.reported_totals_sha256,
                "rows": len(inputs.reported_totals),
            },
        },
        "summary": {
            "groups": len(groups),
            **{status.value: counts[status] for status in Outcome},
        },
        "groups": [_group_payload(group) for group in groups],
    }


def encode_report(report: dict[str, object]) -> bytes:
    return (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")


def write_report(report: dict[str, object], *, saved_run_id: UUID | None = None) -> int:
    stdout = sys.stdout
    if stdout is not None:
        payload = encode_report(report)
        try:
            if stdout.buffer.write(payload) == len(payload):
                stdout.flush()
                return 0
        except OSError:
            pass

        # Close the failed stream so Python does not flush it again at shutdown.
        with suppress(OSError):
            stdout.close()

    message = "spuer: could not write the JSON report to stdout"
    if saved_run_id is not None:
        message += f". Run {saved_run_id} was saved."
    print(message, file=sys.stderr)
    return 4
