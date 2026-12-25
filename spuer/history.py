import argparse
import json
import os
import sys
from contextlib import contextmanager
from uuid import UUID, uuid4

from .report import write_report


class HistoryError(RuntimeError):
    """A reconciliation run could not be saved or retrieved."""


def _database_conninfo(dsn: str) -> str | None:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    parameters = conninfo_to_dict(dsn)
    endpoint_keys = ("host", "hostaddr", "port")
    # libpq treats empty entries in an endpoint list as defaults.
    has_endpoint = any(any(parameters.get(key, "").split(",")) for key in endpoint_keys)
    if not (has_endpoint or parameters.get("dbname") or parameters.get("service")):
        return None

    has_host = any(parameters.get("host", "").split(","))
    if has_host and "hostaddr" not in parameters:
        # An empty hostaddr overrides both service-file and environment defaults.
        parameters["hostaddr"] = ""
        dsn = make_conninfo(**parameters)

    service = parameters.get("service", os.environ.get("PGSERVICE"))
    # Psycopg examines endpoint defaults before libpq applies the service.
    if service and any(
        key not in parameters and os.environ.get(f"PG{key.upper()}")
        for key in endpoint_keys
    ):
        raise HistoryError(
            "a PostgreSQL service cannot use inherited endpoint settings. "
            "Unset PGHOST, PGHOSTADDR and PGPORT or set the corresponding "
            "parameters in the connection string."
        )
    return dsn


def _open_connection(action: str):
    dsn = os.environ.get("SPUER_DATABASE_URL", "")
    missing_configuration = (
        "set SPUER_DATABASE_URL with a PostgreSQL database name, service or endpoint"
    )
    if not dsn.strip():
        raise HistoryError(missing_configuration)

    try:
        import psycopg
    except ImportError as exc:
        raise HistoryError(
            "install the PostgreSQL extra with uv sync --extra postgres"
        ) from exc

    try:
        conninfo = _database_conninfo(dsn)
        if conninfo is None:
            raise HistoryError(missing_configuration)
        return psycopg.connect(conninfo, connect_timeout=5)
    except (psycopg.Error, UnicodeError) as exc:
        raise HistoryError(
            f"could not connect to PostgreSQL to {action}. "
            "Check SPUER_DATABASE_URL, server availability and access."
        ) from exc


@contextmanager
def _connect(action: str):
    connection = _open_connection(action)
    import psycopg

    try:
        with connection:
            yield connection
    except psycopg.errors.UndefinedTable as exc:
        raise HistoryError(
            "PostgreSQL history tables are missing. "
            "Apply sql/001_reconciliation_history.sql to the configured database."
        ) from exc
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HistoryError(
            f"PostgreSQL denied permission to {action}. Check the history table grants."
        ) from exc
    except psycopg.Error as exc:
        detail = f" (SQLSTATE {exc.sqlstate})" if exc.sqlstate else ""
        raise HistoryError(f"could not {action} in PostgreSQL{detail}") from exc


def save_run(report: dict[str, object]) -> UUID:
    run_id = uuid4()
    metadata = report.copy()
    groups = metadata.pop("groups")
    with _connect("save the run") as connection:
        connection.execute(
            "INSERT INTO reconciliation_runs (run_id, metadata) VALUES (%s, %s::jsonb)",
            (run_id, json.dumps(metadata)),
        )
        connection.execute(
            """
            INSERT INTO reconciliation_groups (run_id, group_number, result)
            SELECT %s, item.ordinal, item.result
            FROM jsonb_array_elements(%s::jsonb) WITH ORDINALITY AS item(result, ordinal)
            ORDER BY item.ordinal
            """,
            (run_id, json.dumps(groups)),
        )
    return run_id


def load_run(run_id: UUID) -> dict[str, object]:
    with _connect("retrieve the run") as connection:
        row = connection.execute(
            """
            SELECT run.metadata || jsonb_build_object('groups', (
                SELECT jsonb_agg(group_result.result ORDER BY group_result.group_number)
                FROM reconciliation_groups AS group_result
                WHERE group_result.run_id = run.run_id
            ))
            FROM reconciliation_runs AS run
            WHERE run.run_id = %s
            """,
            (run_id,),
        ).fetchone()
    if row is None:
        raise HistoryError(f"run {run_id} was not found")

    report = row[0]
    groups = report["groups"]
    summary = report.get("summary")
    expected_count = summary.get("groups") if isinstance(summary, dict) else None
    if not groups or type(expected_count) is not int or len(groups) != expected_count:
        raise HistoryError(f"run {run_id} has an inconsistent saved group count")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Retrieve a saved reconciliation run.")
    parser.add_argument("run_id", type=UUID, help="Saved run identifier")
    args = parser.parse_args()

    try:
        report = load_run(args.run_id)
    except HistoryError as exc:
        print(f"spuer: {exc}", file=sys.stderr)
        return 3

    return write_report(report)


if __name__ == "__main__":
    sys.exit(main())
