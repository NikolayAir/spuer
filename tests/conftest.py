import os
from pathlib import Path
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def postgres_connection(monkeypatch):
    test_dsn = os.environ.get("SPUER_TEST_DATABASE_URL")
    if not test_dsn:
        pytest.skip("set SPUER_TEST_DATABASE_URL to run PostgreSQL tests")

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema = f"spuer_test_{uuid4().hex}"
    schema_name = sql.Identifier(schema)
    test_schema_dsn = make_conninfo(test_dsn, options=f"-c search_path={schema}")
    with psycopg.connect(test_dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(schema_name))
        try:
            monkeypatch.setenv("SPUER_DATABASE_URL", test_schema_dsn)
            with psycopg.connect(test_schema_dsn, autocommit=True) as connection:
                yield connection
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema_name))


@pytest.fixture
def history_db(postgres_connection):
    migration = ROOT / "sql" / "001_reconciliation_history.sql"
    postgres_connection.execute(migration.read_text(encoding="utf-8"))
    return postgres_connection
