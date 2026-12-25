from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..reconciliation import Outcome
from .queries import GROUPS_PER_PAGE, WorkspaceError, list_runs, read_run_page

DIRECTORY = Path(__file__).parent
OUTCOME_LABELS = {
    Outcome.MATCHED.value: "Matched",
    Outcome.DIFFERENCE.value: "Amount difference",
    Outcome.MISSING_TOTAL.value: "Missing reported total",
    Outcome.MISSING_DETAIL.value: "Missing source positions",
}
Page = Annotated[int, Query(ge=1, le=2_147_483_647)]
GroupView = Literal["all", "needs-review"]

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=DIRECTORY / "static"), name="static")
templates = Jinja2Templates(directory=DIRECTORY / "templates")


def _amount(value: Decimal, signed: bool = False) -> str:
    if signed and value > 0:
        return format(value, "+,.2f")
    return format(value, ",.2f").replace("-", "−")


def _save_time(value: datetime) -> str:
    return value.isoformat(sep=" ", timespec="seconds")


templates.env.filters.update(amount=_amount, save_time=_save_time)
templates.env.globals.update(outcome_labels=OUTCOME_LABELS)


def _problem(request: Request, status: int, title: str, message: str, *, run_url=None):
    return templates.TemplateResponse(
        request,
        "problem.html",
        {"title": title, "message": message, "run_url": run_url},
        status_code=status,
    )


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, exc: RequestValidationError):
    return _problem(
        request, 400, "Invalid request", "Check the run ID, group view or page number."
    )


@app.exception_handler(WorkspaceError)
def unavailable_history(request: Request, exc: WorkspaceError):
    return _problem(request, 503, "Saved runs unavailable", str(exc))


@app.get("/", response_class=HTMLResponse)
def history(request: Request, page: Page = 1):
    runs, has_next = list_runs(page)
    if page > 1 and not runs:
        return _problem(
            request, 404, "History page unavailable", "Choose a recent run."
        )
    return templates.TemplateResponse(
        request,
        "history.html",
        {"runs": runs, "page": page, "has_next": has_next},
    )


@app.get("/runs/open")
def open_run(request: Request, run_id: UUID, history_page: Page = 1):
    return RedirectResponse(
        request.url_for("inspect_run", run_id=run_id).include_query_params(
            history_page=history_page
        ),
        status_code=303,
    )


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def inspect_run(
    request: Request,
    run_id: UUID,
    view: GroupView = "all",
    page: Page = 1,
    history_page: Page = 1,
):
    result = read_run_page(run_id, view == "needs-review", page)
    if result is None:
        return _problem(request, 404, "Run not found", f"No saved run has ID {run_id}.")

    run, selected_count, groups = result
    if page > 1 and not groups:
        return _problem(
            request,
            404,
            "Group page unavailable",
            "Open the first page of this selection.",
            run_url=request.url_for("inspect_run", run_id=run_id).include_query_params(
                view=view, history_page=history_page
            ),
        )

    offset = (page - 1) * GROUPS_PER_PAGE
    return templates.TemplateResponse(
        request,
        "run.html",
        {
            "run": run,
            "groups": groups,
            "view": view,
            "selected_count": selected_count,
            "first_group": offset + 1,
            "last_group": offset + len(groups),
            "page": page,
            "has_next": offset + len(groups) < selected_count,
            "history_page": history_page,
        },
    )
