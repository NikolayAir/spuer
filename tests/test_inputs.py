import hashlib

import pytest

from spuer.inputs import InputError, Position, ReportedTotal, read_inputs

POSITION_HEADER = "fund_id,as_of,currency,position_id,market_value\n"
TOTAL_HEADER = "fund_id,as_of,currency,reported_total\n"
VALID_POSITION = "001,2026-11-30,EUR,0007,12.34\n"
VALID_TOTAL = "001,2026-11-30,EUR,12.34\n"


@pytest.fixture
def paths(tmp_path):
    positions = tmp_path / "positions.csv"
    totals = tmp_path / "reported_totals.csv"
    positions.write_text(POSITION_HEADER + VALID_POSITION, encoding="utf-8")
    totals.write_text(TOTAL_HEADER + VALID_TOTAL, encoding="utf-8")
    return positions, totals


def test_inputs_preserve_identifiers_and_hash_the_original_bytes(paths):
    positions, totals = paths
    raw = (POSITION_HEADER + VALID_POSITION).replace("\n", "\r\n").encode()
    positions.write_bytes(raw)
    loaded = read_inputs(positions, totals)

    key = ("001", "2026-11-30", "EUR")
    assert loaded.positions == (Position(key, "0007", 1234, 2),)
    assert loaded.reported_totals == (ReportedTotal(key, 1234, 2),)
    assert loaded.positions_sha256 == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (",2026-11-30,EUR,P1,1.00", "invalid fund_id"),
        ("A,20261130,EUR,P1,1.00", "YYYY-MM-DD"),
        ("A,2026-11-31,EUR,P1,1.00", "YYYY-MM-DD"),
        ("A,2026-11-30,JPY,P1,1.00", "currency"),
        ("A,2026-11-30,EUR,,1.00", "invalid position_id"),
        ("A,2026-11-30,EUR,P1", "expected 5 fields"),
        ("A,2026-11-30,EUR,P1,1.00,extra", "expected 5 fields"),
        ('A,2026-11-30,EUR,P1,"1.00', "invalid CSV"),
    ],
)
def test_rejects_malformed_positions_with_the_source_line(paths, row, reason):
    positions, totals = paths
    positions.write_text(POSITION_HEADER + row + "\n", encoding="utf-8")

    with pytest.raises(InputError, match=rf"positions\.csv:2: .*{reason}"):
        read_inputs(positions, totals)


@pytest.mark.parametrize(
    "value", ["", "NaN", "Infinity", "12.3", "1e2", " 12.34", "10000000000.00"]
)
def test_rejects_invalid_reported_amounts(paths, value):
    positions, totals = paths
    totals.write_text(TOTAL_HEADER + f"001,2026-11-30,EUR,{value}\n", encoding="utf-8")

    with pytest.raises(InputError, match="reported_totals.csv:2: reported_total"):
        read_inputs(positions, totals)


def test_rejects_duplicate_position_for_one_fund_and_date(paths):
    positions, totals = paths
    positions.write_text(
        POSITION_HEADER + VALID_POSITION + "001,2026-11-30,USD,0007,12.34\n",
        encoding="utf-8",
    )

    with pytest.raises(
        InputError, match=r"positions\.csv:3: duplicate position.*line 2"
    ):
        read_inputs(positions, totals)


def test_rejects_duplicate_reported_group(paths):
    positions, totals = paths
    totals.write_text(TOTAL_HEADER + VALID_TOTAL * 2, encoding="utf-8")

    with pytest.raises(InputError, match="duplicate reported total.*line 2"):
        read_inputs(positions, totals)


def test_rejects_two_empty_feeds(paths):
    positions, totals = paths
    positions.write_text(POSITION_HEADER, encoding="utf-8")
    totals.write_text(TOTAL_HEADER, encoding="utf-8")

    with pytest.raises(InputError, match="no data rows"):
        read_inputs(positions, totals)


def test_rejects_a_different_header(paths):
    positions, totals = paths
    totals.write_text("currency,fund_id,as_of,reported_total\n", encoding="utf-8")

    with pytest.raises(InputError, match="expected header"):
        read_inputs(positions, totals)
