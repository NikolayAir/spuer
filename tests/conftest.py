import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(params=[(), ("-u",)], ids=["buffered", "unbuffered"])
def cli_with_closed_stdout(request, monkeypatch):
    monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)

    def run(module, *args):
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as target:
            return subprocess.run(
                [sys.executable, *request.param, "-m", module, *map(str, args)],
                cwd=ROOT,
                stdout=target,
                stderr=subprocess.PIPE,
                check=False,
                timeout=15,
            )

    return run


@pytest.fixture
def postgres_connection(monkeypatch):
    test_dsn = os.environ.get("SPUER_TEST_DATABASE_URL", "")
    if not test_dsn.strip():
        message = "Set SPUER_TEST_DATABASE_URL to run PostgreSQL tests"
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail(message, pytrace=False)
        pytest.skip(message)

    try:
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
    except ImportError:
        pytest.fail(
            "Install the PostgreSQL extra to run PostgreSQL tests", pytrace=False
        )

    from spuer.history import HistoryError, _database_conninfo

    schema = f"spuer_test_{uuid4().hex}"
    schema_name = sql.Identifier(schema)
    with ExitStack() as cleanup:
        try:
            conninfo = _database_conninfo(test_dsn)
            if conninfo is None:
                pytest.fail(
                    "Set SPUER_TEST_DATABASE_URL with a database name, service or endpoint",
                    pytrace=False,
                )
            db = cleanup.enter_context(psycopg.connect(conninfo, autocommit=True))
            db.execute(sql.SQL("CREATE SCHEMA {}").format(schema_name))
            cleanup.callback(
                db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema_name)
            )
            options = f"{db.info.options} -c search_path={schema}".lstrip()
            test_schema_dsn = make_conninfo(conninfo, options=options)
            connection = cleanup.enter_context(
                psycopg.connect(test_schema_dsn, autocommit=True)
            )
        except HistoryError as exc:
            pytest.fail(str(exc), pytrace=False)
        except (psycopg.Error, UnicodeError):
            pytest.fail(
                "Could not set up PostgreSQL tests. "
                "Check SPUER_TEST_DATABASE_URL, server access and schema permissions.",
                pytrace=False,
            )
        monkeypatch.setenv("SPUER_DATABASE_URL", test_schema_dsn)
        yield connection


@pytest.fixture
def history_db(postgres_connection):
    migration = ROOT / "sql" / "001_reconciliation_history.sql"
    postgres_connection.execute(migration.read_text(encoding="utf-8"))
    return postgres_connection
