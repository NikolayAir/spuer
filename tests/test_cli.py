import hashlib
import json
import subprocess
import sys
from codecs import BOM_UTF8
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
POSITIONS = (
    "fund_id,as_of,currency,position_id,market_value\n"
    "001,2026-11-30,EUR,P1,0.10\n"
    "001,2026-11-30,EUR,P2,0.20\n"
)


def run_spuer(positions, totals):
    return subprocess.run(
        [sys.executable, "-m", "spuer", str(positions), str(totals)],
        cwd=ROOT,
        capture_output=True,
        check=False,
        timeout=15,
    )


@pytest.mark.parametrize(
    ("reported", "exit_code", "status", "difference"),
    [("0.30", 0, "matched", "0.00"), ("0.31", 1, "difference", "-0.01")],
)
def test_cli_status_and_exact_report(tmp_path, reported, exit_code, status, difference):
    positions = tmp_path / "positions.csv"
    totals = tmp_path / "totals.csv"
    positions.write_text(POSITIONS, encoding="utf-8")
    totals.write_text(
        f"fund_id,as_of,currency,reported_total\n001,2026-11-30,EUR,{reported}\n",
        encoding="utf-8",
    )
    original = positions.read_bytes(), totals.read_bytes()

    result = run_spuer(positions, totals)

    assert result.returncode == exit_code
    assert result.stderr == b""
    report = json.loads(result.stdout)
    assert report["schema_version"] == report["rules"]["version"] == 1
    assert report["summary"][status] == 1
    assert report["inputs"] == {
        "positions": {"rows": 2, "sha256": hashlib.sha256(original[0]).hexdigest()},
        "reported_totals": {
            "rows": 1,
            "sha256": hashlib.sha256(original[1]).hexdigest(),
        },
    }
    assert report["groups"] == [
        {
            "fund_id": "001",
            "as_of": "2026-11-30",
            "currency": "EUR",
            "status": status,
            "calculated_total": "0.30",
            "reported_total": reported,
            "difference": difference,
            "positions": [
                {"line": 2, "position_id": "P1"},
                {"line": 3, "position_id": "P2"},
            ],
            "reported_line": 2,
        }
    ]
    assert run_spuer(positions, totals).stdout == result.stdout
    assert (positions.read_bytes(), totals.read_bytes()) == original


def test_initial_bom_changes_fingerprints_and_preserves_groups(tmp_path):
    positions = tmp_path / "positions.csv"
    totals = tmp_path / "totals.csv"
    positions_bytes = POSITIONS.replace(",P1,", ",0007,").encode("utf-8")
    totals_bytes = b"fund_id,as_of,currency,reported_total\n001,2026-11-30,EUR,0.31\n"
    paths = (positions, totals)
    original = (positions_bytes, totals_bytes)
    reports = []
    for prefix in (b"", BOM_UTF8):
        for path, content in zip(paths, original, strict=True):
            path.write_bytes(prefix + content)
        result = run_spuer(*paths)
        assert result.returncode == 1, result.stderr
        assert result.stderr == b""
        report = json.loads(result.stdout)
        assert report["inputs"] == {
            "positions": {
                "rows": 2,
                "sha256": hashlib.sha256(prefix + positions_bytes).hexdigest(),
            },
            "reported_totals": {
                "rows": 1,
                "sha256": hashlib.sha256(prefix + totals_bytes).hexdigest(),
            },
        }
        reports.append(report)

    plain, marked = reports
    assert marked["groups"] == plain["groups"]
    assert marked["summary"] == plain["summary"]
    assert all(
        marked["inputs"][name]["sha256"] != plain["inputs"][name]["sha256"]
        for name in plain["inputs"]
    )
    group = marked["groups"][0]
    assert group["fund_id"] == "001"
    assert group["positions"][0] == {"line": 2, "position_id": "0007"}
    assert group["difference"] == "-0.01"


@pytest.mark.parametrize("amount", ["NaN", "0001.20"])
def test_cli_rejects_an_invalid_input_without_a_partial_report(tmp_path, amount):
    positions = tmp_path / "positions.csv"
    totals = tmp_path / "totals.csv"
    positions.write_text(POSITIONS, encoding="utf-8")
    totals.write_text(
        f"fund_id,as_of,currency,reported_total\n001,2026-11-30,EUR,{amount}\n",
        encoding="utf-8",
    )

    result = run_spuer(positions, totals)

    assert result.returncode == 2
    assert result.stdout == b""
    assert b"totals.csv:2: reported_total" in result.stderr
    assert b"without leading zeros" in result.stderr


def test_bundled_example_has_all_four_outcomes():
    example = ROOT / "examples"
    result = run_spuer(example / "positions.csv", example / "reported_totals.csv")

    assert result.returncode == 1
    assert result.stderr == b""
    report = json.loads(result.stdout)
    assert report["summary"] == {
        "groups": 4,
        "matched": 1,
        "difference": 1,
        "missing_total": 1,
        "missing_detail": 1,
    }
    assert [(g["fund_id"], g["status"], g["difference"]) for g in report["groups"]] == [
        ("DEMO-A", "matched", "0.00"),
        ("DEMO-B", "difference", "-10.00"),
        ("DEMO-C", "missing_total", None),
        ("DEMO-D", "missing_detail", None),
    ]
    assert report["groups"][3]["calculated_total"] is None
    assert report["groups"][3]["reported_total"] == "0.00"


def test_cli_reports_output_failure(cli_with_closed_stdout):
    example = ROOT / "examples"
    result = cli_with_closed_stdout(
        "spuer", example / "positions.csv", example / "reported_totals.csv"
    )

    assert result.returncode == 4
    assert result.stderr == b"spuer: could not write the JSON report to stdout\n"
