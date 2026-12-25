from contextlib import contextmanager
from uuid import UUID

from psycopg import Error, errors
from psycopg.rows import dict_row

from ..history import HistoryError, _open_connection
from ..reconciliation import Outcome

RUNS_PER_PAGE = 25
GROUPS_PER_PAGE = 50
REVIEW_OUTCOMES = [
    Outcome.DIFFERENCE.value,
    Outcome.MISSING_TOTAL.value,
    Outcome.MISSING_DETAIL.value,
]


class WorkspaceError(RuntimeError):
    """Saved results are unavailable, with a diagnostic safe to show locally."""


def _missing_history() -> WorkspaceError:
    return WorkspaceError(
        "The PostgreSQL history tables could not be resolved. "
        "Check the reader's search_path and USAGE on the history schema. "
        "Apply sql/001_reconciliation_history.sql when initialising the history tables."
    )


@contextmanager
def _read_cursor():
    try:
        with _open_connection("inspect saved runs") as connection:
            connection.read_only = True
            with connection.cursor(row_factory=dict_row) as cursor:
                yield cursor
    except HistoryError as exc:
        raise WorkspaceError(str(exc)) from exc
    except errors.UndefinedTable as exc:
        raise _missing_history() from exc
    except errors.InsufficientPrivilege as exc:
        raise WorkspaceError(
            "PostgreSQL denied access to the saved runs. "
            "Check the reader's schema and SELECT privileges."
        ) from exc
    except Error as exc:
        raise WorkspaceError(
            "The saved runs could not be read from PostgreSQL. "
            "Check server availability and the reader configuration."
        ) from exc


def list_runs(page: int):
    with _read_cursor() as cursor:
        rows = cursor.execute(
            """
            SELECT run_id, saved_at
            FROM reconciliation_runs
            ORDER BY saved_at DESC, run_id DESC
            LIMIT %s OFFSET %s
            """,
            (RUNS_PER_PAGE + 1, (page - 1) * RUNS_PER_PAGE),
        ).fetchall()
    return rows[:RUNS_PER_PAGE], len(rows) > RUNS_PER_PAGE


def read_run_page(run_id: UUID, needs_review: bool, page: int):
    offset = (page - 1) * GROUPS_PER_PAGE
    with _read_cursor() as cursor:
        run = cursor.execute(
            """
            SELECT run_id, saved_at, metadata -> 'summary' AS summary,
                   to_regclass('reconciliation_groups') IS NOT NULL AS has_groups
            FROM reconciliation_runs
            WHERE run_id = %s
            """,
            (run_id,),
        ).fetchone()
        if run is None:
            return None
        if not run["has_groups"]:
            raise _missing_history()

        summary = run["summary"]
        selected_count = (
            sum(summary[outcome] for outcome in REVIEW_OUTCOMES)
            if needs_review
            else summary["groups"]
        )
        if page > 1 and offset >= selected_count:
            return run, selected_count, []

        try:
            groups = cursor.execute(
                """
                SELECT fund_id, as_of, currency, status,
                       calculated_total, reported_total, difference
                FROM reconciliation_group_results
                WHERE run_id = %s AND (NOT %s OR status = ANY(%s))
                ORDER BY fund_id COLLATE "C", as_of, currency COLLATE "C"
                LIMIT %s OFFSET %s
                """,
                (run_id, needs_review, REVIEW_OUTCOMES, GROUPS_PER_PAGE, offset),
            ).fetchall()
        except errors.UndefinedTable as exc:
            raise WorkspaceError(
                "The PostgreSQL reporting view could not be resolved. "
                "Check the reader's search_path and USAGE on the reporting schema. "
                "Apply sql/002_reconciliation_group_results.sql when creating the view."
            ) from exc

        if len(groups) != min(GROUPS_PER_PAGE, selected_count - offset):
            raise WorkspaceError("The saved outcome counts and group results disagree.")
    return run, selected_count, groups
