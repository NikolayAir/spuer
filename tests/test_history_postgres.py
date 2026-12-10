import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]
POSITIONS = ROOT / "examples" / "positions.csv"
TOTALS = ROOT / "examples" / "reported_totals.csv"
pytestmark = pytest.mark.postgres


def set_libpq_defaults(monkeypatch):
    from psycopg.conninfo import conninfo_to_dict

    for key, value in conninfo_to_dict(os.environ["SPUER_DATABASE_URL"]).items():
        name = "PGDATABASE" if key == "dbname" else f"PG{key.upper()}"
        monkeypatch.setenv(name, value)


def configure_history_service(history_db, monkeypatch, tmp_path, **overrides):
    settings = {
        "host": history_db.info.host,
        "port": history_db.info.port,
        "dbname": history_db.info.dbname,
        "options": history_db.info.options,
        **overrides,
    }
    service_file = tmp_path / "pg_service.conf"
    service_file.write_text(
        "[spuer-history]\n"
        + "".join(f"{key}={value}\n" for key, value in settings.items()),
        encoding="utf-8",
    )
    monkeypatch.setenv("PGSERVICEFILE", str(service_file))
    for variable in ("PGSERVICE", "PGHOST", "PGHOSTADDR", "PGPORT"):
        monkeypatch.delenv(variable, raising=False)


def cli(module, *args):
    return subprocess.run(
        [sys.executable, "-m", module, *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        check=False,
        timeout=15,
    )


def saved_id(result):
    assert result.returncode == 1, result.stderr.decode()
    return UUID(result.stderr.decode().removeprefix("spuer: saved run ").strip())


def test_saved_runs_reproduce_the_original_reports(history_db, tmp_path):
    earlier = cli("spuer", "--save", POSITIONS, TOTALS)
    repeated = cli("spuer", "--save", POSITIONS, TOTALS)
    later_totals = tmp_path / "later_totals.csv"
    later_totals.write_text(
        "fund_id,as_of,currency,reported_total\n"
        "DEMO-A,2026-11-30,EUR,1000.00\n"
        "DEMO-B,2026-11-30,EUR,240.00\n"
        "DEMO-D,2026-11-30,EUR,0.00\n",
        encoding="utf-8",
    )
    later = cli("spuer", "--save", POSITIONS, later_totals)
    runs = {saved_id(result): result.stdout for result in (earlier, repeated, later)}
    assert len(runs) == 3
    assert history_db.execute(
        "SELECT COUNT(*) FROM reconciliation_runs"
    ).fetchone() == (3,)
    assert history_db.execute(
        "SELECT COUNT(*) FROM reconciliation_groups"
    ).fetchone() == (12,)

    plain = cli("spuer", POSITIONS, TOTALS)
    assert (plain.returncode, plain.stderr, plain.stdout) == (1, b"", earlier.stdout)
    assert repeated.stdout == earlier.stdout
    for (run_id, original_bytes), totals, expected in zip(
        runs.items(),
        (TOTALS, TOTALS, later_totals),
        (("difference", "250.00", "-10.00"),) * 2 + (("matched", "240.00", "0.00"),),
        strict=True,
    ):
        retrieved = cli("spuer.history", run_id)
        assert (retrieved.returncode, retrieved.stderr, retrieved.stdout) == (
            0,
            b"",
            original_bytes,
        )
        report = json.loads(retrieved.stdout)
        assert report["schema_version"] == 1
        assert report["rules"] == {
            "id": "fund-position-total",
            "version": 1,
            "group_by": ["fund_id", "as_of", "currency"],
            "currency_scale": 2,
            "tolerance_minor": 0,
            "difference": "calculated_minus_reported",
        }
        assert report["inputs"] == {
            "positions": {
                "rows": 4,
                "sha256": hashlib.sha256(POSITIONS.read_bytes()).hexdigest(),
            },
            "reported_totals": {
                "rows": 3,
                "sha256": hashlib.sha256(totals.read_bytes()).hexdigest(),
            },
        }
        group = report["groups"][1]
        assert group["fund_id"] == "DEMO-B"
        assert group["calculated_total"] == "240.00"
        assert group["positions"] == [{"line": 4, "position_id": "P003"}]
        assert group["reported_line"] == 3
        assert (
            group["status"],
            group["reported_total"],
            group["difference"],
        ) == expected


def test_committed_run_remains_available_after_output_failure(
    history_db, cli_with_closed_stdout
):
    result = cli_with_closed_stdout("spuer", "--save", POSITIONS, TOTALS)

    assert result.returncode == 4
    [(run_id,)] = history_db.execute(
        "SELECT run_id FROM reconciliation_runs"
    ).fetchall()
    diagnostic = (
        f"spuer: could not write the JSON report to stdout. Run {run_id} was saved."
    )
    assert result.stderr.decode().splitlines() == [diagnostic]
    original = cli("spuer", POSITIONS, TOTALS)
    retrieved = cli("spuer.history", run_id)
    assert (retrieved.returncode, retrieved.stderr, retrieved.stdout) == (
        0,
        b"",
        original.stdout,
    )


def test_saved_report_retrieval_reports_output_failure(
    history_db, cli_with_closed_stdout
):
    saved = cli("spuer", "--save", POSITIONS, TOTALS)
    run_id = saved_id(saved)
    result = cli_with_closed_stdout("spuer.history", run_id)

    assert result.returncode == 4
    assert result.stderr == b"spuer: could not write the JSON report to stdout\n"
    assert cli("spuer.history", run_id).stdout == saved.stdout


def test_group_write_failure_rolls_back_the_run(history_db):
    existing = cli("spuer", "--save", POSITIONS, TOTALS)
    existing_id = saved_id(existing)
    history_db.execute(
        """
        CREATE FUNCTION reject_second_group() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.group_number = 2 AND EXISTS (
                SELECT 1 FROM reconciliation_groups
                WHERE run_id = NEW.run_id AND group_number = 1
            ) THEN
                RAISE check_violation USING MESSAGE = 'deliberate group write failure';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER reject_second_group BEFORE INSERT ON reconciliation_groups
        FOR EACH ROW EXECUTE FUNCTION reject_second_group();
        """
    )

    failure = cli("spuer", "--save", POSITIONS, TOTALS)

    assert failure.returncode == 3
    assert failure.stdout == b""
    assert b"could not save the run in PostgreSQL (SQLSTATE 23514)" in failure.stderr
    assert history_db.execute("SELECT run_id FROM reconciliation_runs").fetchall() == [
        (existing_id,)
    ]
    assert history_db.execute(
        "SELECT run_id, group_number FROM reconciliation_groups ORDER BY group_number"
    ).fetchall() == [(existing_id, index) for index in range(1, 5)]
    assert cli("spuer.history", existing_id).stdout == existing.stdout


def test_uninitialised_database_explains_how_to_install_the_schema(postgres_connection):
    result = cli("spuer", "--save", POSITIONS, TOTALS)

    assert result.returncode == 3
    assert result.stdout == b""
    assert b"Apply sql/001_reconciliation_history.sql" in result.stderr


def test_missing_run_reports_its_id(history_db):
    missing_id = uuid4()
    result = cli("spuer.history", missing_id)

    assert result.returncode == 3
    assert result.stdout == b""
    assert f"run {missing_id} was not found".encode() in result.stderr


@pytest.mark.parametrize("first_missing_group", [1, 2])
def test_incomplete_run_does_not_return_a_report(history_db, first_missing_group):
    run_id = saved_id(cli("spuer", "--save", POSITIONS, TOTALS))
    history_db.execute(
        "DELETE FROM reconciliation_groups WHERE run_id = %s AND group_number >= %s",
        (run_id, first_missing_group),
    )

    result = cli("spuer.history", run_id)

    assert result.returncode == 3
    assert result.stdout == b""
    assert (
        f"run {run_id} has an inconsistent saved group count".encode() in result.stderr
    )


@pytest.mark.parametrize(
    ("dsn", "diagnostic"),
    [
        pytest.param(" \t ", b"set SPUER_DATABASE_URL", id="whitespace"),
        pytest.param(
            "postgresql://", b"set SPUER_DATABASE_URL", id="empty-postgresql-uri"
        ),
        pytest.param("postgres://", b"set SPUER_DATABASE_URL", id="empty-postgres-uri"),
        pytest.param(
            "postgresql://?connect_timeout=7",
            b"set SPUER_DATABASE_URL",
            id="postgresql-uri-without-target",
        ),
        pytest.param(
            "postgres://?application_name=spuer-test",
            b"set SPUER_DATABASE_URL",
            id="postgres-uri-without-target",
        ),
        pytest.param(
            "user=spuer sslmode=prefer connect_timeout=7",
            b"set SPUER_DATABASE_URL",
            id="keywords-without-target",
        ),
        pytest.param(
            "host='' hostaddr='' port='' dbname='' service='' application_name=spuer-test",
            b"set SPUER_DATABASE_URL",
            id="empty-target-values",
        ),
        pytest.param(
            "host=, hostaddr=, port=,", b"set SPUER_DATABASE_URL", id="empty-endpoints"
        ),
        pytest.param(
            "\udcff",
            b"could not connect to PostgreSQL to save the run",
            id="invalid-utf8",
        ),
    ],
)
def test_invalid_database_url_prevents_a_save(history_db, monkeypatch, dsn, diagnostic):
    import psycopg

    set_libpq_defaults(monkeypatch)
    with psycopg.connect() as fallback:
        assert fallback.execute(
            "SELECT COUNT(*) FROM reconciliation_runs"
        ).fetchone() == (0,)
    monkeypatch.setenv("SPUER_DATABASE_URL", dsn)

    result = cli("spuer", "--save", POSITIONS, TOTALS)

    assert history_db.execute(
        "SELECT COUNT(*) FROM reconciliation_runs"
    ).fetchone() == (0,)
    assert result.returncode == 3
    assert result.stdout == b""
    assert diagnostic in result.stderr


@pytest.mark.parametrize(
    "target",
    [
        "dbname",
        "host",
        "hosts",
        "port",
        "postgresql",
        "postgres",
        "service",
        "inherited-service",
        "service-host",
    ],
)
def test_explicit_database_target_can_use_libpq_defaults(
    history_db, monkeypatch, tmp_path, target
):
    from psycopg.conninfo import make_conninfo

    set_libpq_defaults(monkeypatch)
    if target in {"service", "inherited-service", "service-host"}:
        overrides = {"hostaddr": "invalid-address"} if target == "service-host" else {}
        configure_history_service(history_db, monkeypatch, tmp_path, **overrides)
        dsn = "service=spuer-history"
        if target == "service-host":
            dsn = make_conninfo(
                dsn, host=history_db.info.host, port=history_db.info.port
            )
            monkeypatch.setenv("PGHOST", str(tmp_path / "unused-socket"))
            monkeypatch.setenv("PGHOSTADDR", "invalid-address")
            monkeypatch.setenv("PGPORT", "0")
        elif target == "inherited-service":
            monkeypatch.setenv("PGSERVICE", "spuer-history")
            dsn = make_conninfo(dbname=history_db.info.dbname)
        monkeypatch.setenv("PGOPTIONS", "-c search_path=pg_catalog")
    elif target in {"host", "hosts"}:
        host = history_db.info.host
        if target == "hosts":
            host = f"{tmp_path / 'unused-socket'},{host}"
        dsn = make_conninfo(host=host)
        monkeypatch.setenv("PGHOSTADDR", "invalid-address")
    elif target in {"postgresql", "postgres"}:
        dsn = f"{target}:///{quote(history_db.info.dbname, safe='')}"
    else:
        dsn = make_conninfo(**{target: str(getattr(history_db.info, target))})
    monkeypatch.setenv("SPUER_DATABASE_URL", dsn)

    saved = cli("spuer", "--save", POSITIONS, TOTALS)
    run_id = saved_id(saved)

    assert history_db.execute("SELECT run_id FROM reconciliation_runs").fetchall() == [
        (run_id,)
    ]
    retrieved = cli("spuer.history", run_id)
    assert (retrieved.returncode, retrieved.stderr, retrieved.stdout) == (
        0,
        b"",
        saved.stdout,
    )


@pytest.mark.parametrize("service_source", ["explicit", "inherited"])
@pytest.mark.parametrize(
    ("variable", "profile_available"),
    [
        pytest.param("PGHOST", False, id="reachable-inherited-host"),
        pytest.param("PGHOST", True, id="reachable-profile-host"),
        pytest.param("PGHOSTADDR", True, id="inherited-address"),
        pytest.param("PGPORT", True, id="inherited-port"),
    ],
)
def test_service_rejects_inherited_endpoints(
    history_db, monkeypatch, tmp_path, service_source, variable, profile_available
):
    from psycopg.conninfo import make_conninfo

    unavailable_host = str(tmp_path / "unused-socket")
    profile_host = history_db.info.host if profile_available else unavailable_host
    configure_history_service(history_db, monkeypatch, tmp_path, host=profile_host)
    inherited_endpoints = {
        "PGHOST": unavailable_host if profile_available else history_db.info.host,
        "PGHOSTADDR": "invalid-address",
        "PGPORT": "0",
    }
    monkeypatch.setenv(variable, inherited_endpoints[variable])
    dsn = make_conninfo(password="service-test-secret")
    if service_source == "explicit":
        dsn = make_conninfo(dsn, service="spuer-history")
    else:
        monkeypatch.setenv("PGSERVICE", "spuer-history")
        dsn = make_conninfo(dsn, dbname=history_db.info.dbname)
    monkeypatch.setenv("SPUER_DATABASE_URL", dsn)

    rejected = (
        cli("spuer", "--save", POSITIONS, TOTALS),
        cli("spuer.history", uuid4()),
    )
    for result in rejected:
        assert result.returncode == 3
        assert result.stdout == b""
        assert result.stderr == (
            b"spuer: a PostgreSQL service cannot use inherited endpoint settings. "
            b"Unset PGHOST, PGHOSTADDR and PGPORT or set the corresponding "
            b"parameters in the connection string.\n"
        )
    for table in ("reconciliation_runs", "reconciliation_groups"):
        assert history_db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)


def test_connection_failure_points_to_configuration(postgres_connection, monkeypatch):
    from psycopg.conninfo import make_conninfo

    missing_database = f"spuer_missing_{uuid4().hex}"
    url = make_conninfo(os.environ["SPUER_DATABASE_URL"], dbname=missing_database)
    monkeypatch.setenv("SPUER_DATABASE_URL", url)

    result = cli("spuer", "--save", POSITIONS, TOTALS)

    assert result.returncode == 3
    assert result.stdout == b""
    assert b"could not connect to PostgreSQL to save the run" in result.stderr
    assert b"Check SPUER_DATABASE_URL" in result.stderr
    assert missing_database.encode() not in result.stderr
