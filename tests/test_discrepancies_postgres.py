from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from spuer.history import save_run
from spuer.inputs import read_inputs
from spuer.reconciliation import reconcile
from spuer.report import build_report

ROOT = Path(__file__).resolve().parents[1]
OCTOBER = date(2026, 10, 31)
NOVEMBER = date(2026, 11, 30)

pytestmark = pytest.mark.postgres


def save_comparison(directory, positions, reported_totals):
    directory.mkdir()
    positions_path = directory / "positions.csv"
    totals_path = directory / "reported_totals.csv"
    positions_path.write_text(
        "fund_id,as_of,currency,position_id,market_value\n" + positions,
        encoding="utf-8",
    )
    totals_path.write_text(
        "fund_id,as_of,currency,reported_total\n" + reported_totals,
        encoding="utf-8",
    )
    inputs = read_inputs(positions_path, totals_path)
    return save_run(build_report(inputs, reconcile(inputs)))


def test_query_saved_groups_preserves_amounts_and_outcomes(history_db, tmp_path):
    migration = ROOT / "sql" / "002_reconciliation_group_results.sql"
    history_db.execute(migration.read_text(encoding="utf-8"))
    earlier = save_comparison(
        tmp_path / "earlier",
        "0007,2026-10-31,EUR,P01,0.10\n"
        "0007,2026-10-31,EUR,P02,0.20\n"
        "0007,2026-10-31,USD,P03,5.10\n"
        "0007,2026-10-31,GBP,P04,0.00\n"
        "0008,2026-10-31,EUR,P01,7.00\n",
        "0007,2026-10-31,EUR,0.40\n"
        "0007,2026-10-31,USD,5.00\n"
        "0008,2026-10-31,EUR,8.00\n"
        "0009,2026-10-31,EUR,0.00\n",
    )
    later = save_comparison(
        tmp_path / "later",
        "0007,2026-10-31,EUR,P01,0.30\n0007,2026-11-30,EUR,P01,2.50\n",
        "0007,2026-10-31,EUR,0.30\n0007,2026-11-30,EUR,2.20\n",
    )

    rows = history_db.execute(
        """
        SELECT run_id, fund_id, as_of, currency, status,
               calculated_total, reported_total, difference
        FROM reconciliation_group_results
        WHERE status IN ('difference', 'missing_total', 'missing_detail')
        """
    ).fetchall()
    expected = {
        (
            earlier,
            "0007",
            OCTOBER,
            "EUR",
            "difference",
            Decimal("0.30"),
            Decimal("0.40"),
            Decimal("-0.10"),
        ),
        (
            earlier,
            "0007",
            OCTOBER,
            "USD",
            "difference",
            Decimal("5.10"),
            Decimal("5.00"),
            Decimal("0.10"),
        ),
        (earlier, "0007", OCTOBER, "GBP", "missing_total", Decimal("0.00"), None, None),
        (
            earlier,
            "0008",
            OCTOBER,
            "EUR",
            "difference",
            Decimal("7.00"),
            Decimal("8.00"),
            Decimal("-1.00"),
        ),
        (
            earlier,
            "0009",
            OCTOBER,
            "EUR",
            "missing_detail",
            None,
            Decimal("0.00"),
            None,
        ),
        (
            later,
            "0007",
            NOVEMBER,
            "EUR",
            "difference",
            Decimal("2.50"),
            Decimal("2.20"),
            Decimal("0.30"),
        ),
    }
    assert len(rows) == len(expected)
    assert set(rows) == expected

    same_group = history_db.execute(
        """
        SELECT run_id, status, difference
        FROM reconciliation_group_results
        WHERE fund_id = %s AND as_of = %s AND currency = %s
        """,
        ("0007", OCTOBER, "EUR"),
    ).fetchall()
    assert set(same_group) == {
        (earlier, "difference", Decimal("-0.10")),
        (later, "matched", Decimal("0.00")),
    }

    selected = history_db.execute(
        """
        SELECT run_id, difference
        FROM reconciliation_group_results
        WHERE fund_id = %s AND as_of = %s AND currency = %s AND status = %s
        """,
        ("0007", OCTOBER, "EUR", "difference"),
    ).fetchall()
    assert selected == [(earlier, Decimal("-0.10"))]
