import asyncio
import os
import re
import subprocess
import sys
import tarfile
from contextlib import contextmanager
from html import unescape
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "2dc550abcb9eb417b4166718ec5aba538659c89c"
pytestmark = [pytest.mark.postgres, pytest.mark.web]


@pytest.fixture
def get():
    from httpx import ASGITransport, AsyncClient

    from spuer.web.app import app

    async def request(path, **params):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1",
            follow_redirects=True,
        ) as client:
            return await client.get(path, params=params)

    def get_page(path, **params):
        return asyncio.run(request(path, **params))

    return get_page


@pytest.fixture
def reporting_db(history_db):
    migration = ROOT / "sql/002_reconciliation_group_results.sql"
    history_db.execute(migration.read_text(encoding="utf-8"))
    return history_db


@pytest.fixture
def reader(reporting_db, monkeypatch):
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema = reporting_db.execute("SELECT current_schema()").fetchone()[0]
    role = f"{schema}_reader"
    identifier = sql.Identifier(role)
    password = token_urlsafe(24)
    reporting_db.execute(
        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            identifier, sql.Literal(password)
        )
    )
    try:
        reporting_db.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(schema), identifier
            )
        )
        reporting_db.execute(
            sql.SQL(
                "GRANT SELECT ON reconciliation_runs, reconciliation_group_results TO {}"
            ).format(identifier)
        )
        dsn = make_conninfo(
            os.environ["SPUER_DATABASE_URL"], user=role, password=password
        )

        @contextmanager
        def as_reader():
            with monkeypatch.context() as isolated:
                isolated.setenv("SPUER_DATABASE_URL", dsn)
                yield role

        yield as_reader
    finally:
        reporting_db.execute(sql.SQL("DROP OWNED BY {}").format(identifier))
        reporting_db.execute(sql.SQL("DROP ROLE {}").format(identifier))


def _cli(directory, module, *args):
    return subprocess.run(
        [sys.executable, "-m", module, *map(str, args)],
        cwd=directory,
        capture_output=True,
        check=False,
        timeout=30,
    )


def _save(directory, positions, totals, status):
    result = _cli(directory, "spuer", "--save", positions, totals)
    assert result.returncode == status, result.stderr.decode()
    run_id = result.stderr.decode().removeprefix("spuer: saved run ").strip()
    return UUID(run_id), result.stdout


def _write_inputs(directory, positions, totals):
    directory.mkdir()
    positions_path = directory / "positions.csv"
    totals_path = directory / "totals.csv"
    positions_path.write_text(
        "fund_id,as_of,currency,position_id,market_value\n" + positions,
        encoding="utf-8",
    )
    totals_path.write_text(
        "fund_id,as_of,currency,reported_total\n" + totals, encoding="utf-8"
    )
    return positions_path, totals_path


def _rows(page):
    assert page.status_code == 200
    rows = re.findall(r'<tr\b[^>]*>\s*(<th scope="row".*?)</tr>', page.text, re.DOTALL)
    return [
        [
            unescape(re.sub(r"<[^>]+>", "", value)).strip()
            for value in re.findall(
                r"<(?:th|td)\b[^>]*>(.*?)</(?:th|td)>", row, re.DOTALL
            )
        ]
        for row in rows
    ]


def _saved_rows(connection):
    return (
        connection.execute(
            "SELECT * FROM reconciliation_runs ORDER BY run_id"
        ).fetchall(),
        connection.execute(
            "SELECT * FROM reconciliation_groups ORDER BY run_id, group_number"
        ).fetchall(),
    )


def test_review_released_and_current_runs_read_only(
    reporting_db, reader, get, tmp_path, monkeypatch
):
    from spuer.web import queries

    release_dir = tmp_path / "release"
    release_dir.mkdir()
    archive = subprocess.run(
        ["git", "archive", RELEASE, "spuer", "examples"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        timeout=15,
    )
    with tarfile.open(fileobj=BytesIO(archive.stdout)) as source:
        source.extractall(release_dir, filter="data")
    first, first_report = _save(
        release_dir, "examples/positions.csv", "examples/reported_totals.csv", 1
    )
    inputs = tmp_path / "current"
    positions, totals = _write_inputs(
        inputs, "0007,2025-12-31,GBP,P001,0.00\n", "0007,2025-12-31,GBP,0.00\n"
    )
    second, second_report = _save(ROOT, positions, totals, 0)
    (release_dir / "examples").rename(tmp_path / "released-inputs-moved")
    inputs.rename(tmp_path / "current-inputs-moved")
    before = _saved_rows(reporting_db)

    observed = []
    read_cursor = queries._read_cursor

    @contextmanager
    def observe_transaction():
        with read_cursor() as cursor:
            observed.append(
                cursor.execute(
                    """
                SELECT current_user AS reader, current_setting('transaction_read_only') AS access_mode,
                       has_table_privilege('reconciliation_runs', 'INSERT') AS can_insert,
                       has_table_privilege('reconciliation_groups', 'SELECT') AS can_read_payload
                """
                ).fetchone()
            )
            yield cursor

    with reader() as role, monkeypatch.context() as web:
        web.setattr(queries, "_read_cursor", observe_transaction)
        history = get("/")
        assert history.status_code == 200
        assert history.text.index(str(second)) < history.text.index(str(first))
        report = get("/runs/open", run_id=str(first))
        assert report.url.path == f"/runs/{first}"
        expected = [
            ["DEMO-A", "2026-11-30", "EUR", "Matched", "1,000.00", "1,000.00", "0.00"],
            [
                "DEMO-B",
                "2026-11-30",
                "EUR",
                "Amount difference",
                "240.00",
                "250.00",
                "−10.00",
            ],
            [
                "DEMO-C",
                "2026-11-30",
                "EUR",
                "Missing reported total",
                "70.00",
                "Missing",
                "Missing",
            ],
            [
                "DEMO-D",
                "2026-11-30",
                "EUR",
                "Missing source positions",
                "Missing",
                "0.00",
                "Missing",
            ],
        ]
        assert _rows(report) == expected
        needs_review = get(f"/runs/{first}", view="needs-review")
        assert _rows(needs_review) == expected[1:]
        assert "Run summary <span>4 groups</span>" in needs_review.text
        assert re.findall(r"<dd>(\d+)</dd>", needs_review.text) == ["1", "1", "1", "1"]
        assert "Showing 1–3 of 3 groups" in needs_review.text
        assert "P003" not in report.text and "P003" not in needs_review.text

        matched = get(f"/runs/{second}")
        assert _rows(matched) == [
            ["0007", "2025-12-31", "GBP", "Matched", "0.00", "0.00", "0.00"]
        ]
        empty = get(f"/runs/{second}", view="needs-review")
        assert empty.status_code == 200
        assert "No groups need review." in empty.text
        assert "0 groups in this selection" in empty.text
        assert re.findall(r"<dd>(\d+)</dd>", empty.text) == ["1", "0", "0", "0"]

    assert len(observed) == 5
    assert all(
        transaction
        == {
            "reader": role,
            "access_mode": "on",
            "can_insert": False,
            "can_read_payload": False,
        }
        for transaction in observed
    )
    assert _saved_rows(reporting_db) == before
    for run_id, original in ((first, first_report), (second, second_report)):
        retrieved = _cli(ROOT, "spuer.history", run_id)
        assert (retrieved.returncode, retrieved.stdout, retrieved.stderr) == (
            0,
            original,
            b"",
        )


def test_history_pages_sort_equal_timestamps_by_run_id(history_db, get):
    history_db.cursor().executemany(
        "INSERT INTO reconciliation_runs (run_id, saved_at, metadata) VALUES (%s, %s, '{}')",
        [(UUID(int=number), "2026-01-02T00:00:00+00:00") for number in range(1, 28)]
        + [(UUID(int=99), "2026-01-01T00:00:00+00:00")],
    )
    first, second = get("/"), get("/", page=2)
    assert first.status_code == second.status_code == 200
    assert re.findall(r"<code>([0-9a-f-]{36})</code>", first.text) == [
        str(UUID(int=number)) for number in range(27, 2, -1)
    ]
    assert re.findall(r"<code>([0-9a-f-]{36})</code>", second.text) == [
        str(UUID(int=number)) for number in (2, 1, 99)
    ]
    assert "00:00:00+00:00" in first.text
    assert "Next</a>" in first.text and "Next</a>" not in second.text
    assert get("/", page=3).status_code == 404


def test_group_pagination_keeps_run_and_review_selection(reporting_db, get, tmp_path):
    positions, totals = _write_inputs(
        tmp_path / "many-groups",
        "".join(f"F{i:03},2025-12-31,USD,X,1.00\n" for i in range(103, 0, -1)),
        "".join(f"F{i:03},2025-12-31,USD,2.00\n" for i in range(103, 0, -1)),
    )
    run_id, _ = _save(ROOT, positions, totals, 1)
    link = f"/runs/{run_id}"
    for page, first, last in ((1, 1, 50), (2, 51, 100), (3, 101, 103)):
        response = get(link, view="needs-review", page=page, history_page=2)
        assert [row[0] for row in _rows(response)] == [
            f"F{i:03}" for i in range(first, last + 1)
        ]
        assert f"Showing {first}–{last} of 103 groups" in response.text
        assert "view=needs-review&amp;page=" in response.text
        assert "history_page=2" in response.text
    unavailable = get(link, view="needs-review", page=4, history_page=2)
    assert unavailable.status_code == 404
    assert (
        f'{link}?view=needs-review&amp;history_page=2">Return to group results'
        in unavailable.text
    )


def test_large_group_renders_exact_amounts_and_omits_position_payload(
    reporting_db, get, tmp_path
):
    positions, totals = _write_inputs(
        tmp_path / "many-positions",
        "".join(f"F,2025-12-31,USD,POS{i:05},9999999999.99\n" for i in range(9999)),
        "F,2025-12-31,USD,1.00\n",
    )
    run_id, original = _save(ROOT, positions, totals, 1)
    response = get(f"/runs/{run_id}")
    assert _rows(response) == [
        [
            "F",
            "2025-12-31",
            "USD",
            "Amount difference",
            "99,989,999,999,900.01",
            "1.00",
            "+99,989,999,999,899.01",
        ]
    ]
    assert b"POS09998" in original
    assert "POS09998" not in response.text
    assert len(response.content) < len(original) // 10


def test_empty_history_unknown_run_and_invalid_parameters(reporting_db, get):
    empty = get("/")
    assert empty.status_code == 200
    assert "No saved runs" in empty.text
    path = f"/runs/{uuid4()}"
    unknown = get(path)
    assert unknown.status_code == 404
    assert "Run not found" in unknown.text
    for url, params in (
        ("/", {"page": "0"}),
        ("/", {"page": "99999999999999999999"}),
        ("/runs/open", {"run_id": "invalid"}),
        ("/runs/invalid", {}),
        (path, {"view": "invalid"}),
    ):
        invalid = get(url, **params)
        assert invalid.status_code == 400
        assert "Invalid request" in invalid.text


def test_missing_history_names_first_migration(postgres_connection, get):
    missing = get("/")
    assert missing.status_code == 503
    assert "sql/001_reconciliation_history.sql" in missing.text


def test_missing_reporting_view_names_second_migration(history_db, get):
    run_id, _ = _save(ROOT, "examples/positions.csv", "examples/reported_totals.csv", 1)
    missing = get(f"/runs/{run_id}")
    assert missing.status_code == 503
    assert "sql/002_reconciliation_group_results.sql" in missing.text
    assert "sql/001_reconciliation_history.sql" not in missing.text
    assert "search_path and USAGE on the reporting schema" in missing.text


@pytest.mark.parametrize("hidden_by", ["search_path", "schema_usage"])
def test_hidden_history_guides_reader_to_schema(
    reporting_db, reader, get, monkeypatch, hidden_by
):
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    run_id, _ = _save(ROOT, "examples/positions.csv", "examples/reported_totals.csv", 1)
    schema = reporting_db.execute("SELECT current_schema()").fetchone()[0]
    with reader() as role, monkeypatch.context() as hidden:
        if hidden_by == "search_path":
            dsn = make_conninfo(
                os.environ["SPUER_DATABASE_URL"], options="-c search_path=pg_catalog"
            )
            hidden.setenv("SPUER_DATABASE_URL", dsn)
        else:
            reporting_db.execute(
                sql.SQL("REVOKE USAGE ON SCHEMA {} FROM {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
        for path in ("/", f"/runs/{run_id}"):
            unavailable = get(path)
            assert unavailable.status_code == 503
            assert "search_path and USAGE on the history schema" in unavailable.text
            assert "when initialising the history tables" in unavailable.text
            assert role not in unavailable.text
        if hidden_by == "schema_usage":
            reporting_db.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
            assert get(f"/runs/{run_id}").status_code == 200


def test_insufficient_reader_access_has_safe_guidance(reporting_db, reader, get):
    from psycopg import sql

    with reader() as role:
        reporting_db.execute(
            sql.SQL("REVOKE SELECT ON reconciliation_runs FROM {}").format(
                sql.Identifier(role)
            )
        )
        unavailable = get("/")
    assert unavailable.status_code == 503
    assert "Check the reader's schema and SELECT privileges." in unescape(
        unavailable.text
    )
    assert role not in unavailable.text


def test_connection_error_omits_driver_details(get, monkeypatch, caplog):
    import psycopg

    def reject_connection(*args, **kwargs):
        raise psycopg.OperationalError("driver-private-details")

    monkeypatch.setenv("SPUER_DATABASE_URL", "dbname=spuer password=fixture-password")
    monkeypatch.setattr(psycopg, "connect", reject_connection)
    unavailable = get("/")
    assert unavailable.status_code == 503
    assert (
        "Check SPUER_DATABASE_URL, server availability and access." in unavailable.text
    )
    assert "driver-private-details" not in unavailable.text + caplog.text
    assert "fixture-password" not in unavailable.text + caplog.text


@pytest.mark.browser
def test_results_in_browsers(reporting_db, reader, tmp_path):
    import socket
    from threading import Thread
    from time import sleep

    import uvicorn

    extreme_inputs = _write_inputs(
        tmp_path / "extreme",
        "".join(
            f"FUND-MAX,2025-12-31,USD,P{i:06},-9999999999.99\n" for i in range(100_000)
        ),
        "FUND-MAX,2025-12-31,USD,1.00\n",
    )
    extreme, _ = _save(ROOT, *extreme_inputs, 1)
    long_inputs = _write_inputs(
        tmp_path / "long",
        "".join(f"F{i:03},2025-12-31,USD,P,1.00\n" for i in range(1, 111)),
        "".join(
            f"F{i:03},2025-12-31,USD,{'1.00' if i <= 5 else '2.00'}\n"
            for i in range(1, 111)
        ),
    )
    long_run, _ = _save(ROOT, *long_inputs, 1)

    with reader(), socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                "spuer.web.app:app", log_level="warning", timeout_graceful_shutdown=5
            )
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                sleep(0.05)
            else:
                pytest.fail("The browser regression server did not start")
            subprocess.run(
                [
                    "node",
                    str(ROOT / "tests/browser/saved-runs.cjs"),
                    str(port),
                    str(extreme),
                    str(long_run),
                ],
                cwd=ROOT,
                check=True,
                timeout=90,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
