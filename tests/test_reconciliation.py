import pytest

from spuer.inputs import Inputs, Position, ReportedTotal
from spuer.reconciliation import Outcome, reconcile

DATE = "2026-11-30"


def test_compares_both_sides_and_preserves_a_reported_zero():
    a, b, c, d = ((fund, DATE, "EUR") for fund in "ABCD")
    positions = (
        Position(c, "P4", 7000, 2),
        Position(a, "P1", 60000, 3),
        Position(b, "P3", 24000, 4),
        Position(a, "P2", 40000, 5),
    )
    totals = (
        ReportedTotal(d, 0, 2),
        ReportedTotal(a, 100000, 3),
        ReportedTotal(b, 25000, 4),
    )
    groups = reconcile(Inputs(positions, totals, "", ""))

    assert [group.key for group in groups] == [a, b, c, d]
    assert [group.status for group in groups] == [
        Outcome.MATCHED,
        Outcome.DIFFERENCE,
        Outcome.MISSING_TOTAL,
        Outcome.MISSING_DETAIL,
    ]
    assert groups[0].positions == (positions[1], positions[3])
    assert groups[1].difference_minor == -1000
    assert groups[1].reported_line == 4
    assert groups[2].reported_minor is None
    assert groups[3].calculated_minor is None
    assert groups[3].reported_minor == 0
    assert groups[3].difference_minor is None


def test_comparison_keeps_reporting_dates_and_currencies_separate():
    prior = ("A", "2026-11-29", "EUR")
    current = ("A", DATE, "EUR")
    other_currency = ("A", DATE, "USD")
    positions = (
        Position(prior, "P1", 1999, 2),
        Position(current, "P1", 10, 3),
        Position(current, "P2", 20, 4),
        Position(other_currency, "P3", -30, 5),
    )
    totals = (ReportedTotal(current, 30, 2), ReportedTotal(other_currency, -30, 3))

    groups = reconcile(Inputs(positions, totals, "", ""))

    assert [(g.key, g.status, g.calculated_minor) for g in groups] == [
        (prior, Outcome.MISSING_TOTAL, 1999),
        (current, Outcome.MATCHED, 30),
        (other_currency, Outcome.MATCHED, -30),
    ]


def test_outer_join_keeps_integers_above_float_precision():
    key = ("A", DATE, "EUR")
    value = 999_999_999_999
    positions = tuple(Position(key, f"P{i}", value, i + 2) for i in range(9009))
    totals = (ReportedTotal(("B", DATE, "EUR"), 0, 2),)

    groups = reconcile(Inputs(positions, totals, "", ""))

    assert groups[0].calculated_minor == 9_008_999_999_990_991
    assert groups[1].calculated_minor is None


@pytest.mark.parametrize("positions_present", [True, False])
def test_a_header_only_feed_still_reports_the_other_side(positions_present):
    key = ("A", DATE, "EUR")
    positions = (Position(key, "P1", 100, 2),) if positions_present else ()
    totals = () if positions_present else (ReportedTotal(key, 0, 2),)
    groups = reconcile(Inputs(positions, totals, "", ""))

    expected = Outcome.MISSING_TOTAL if positions_present else Outcome.MISSING_DETAIL
    assert [g.status for g in groups] == [expected]
