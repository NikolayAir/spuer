# Spuer

*Op der richteger Spuer.* — *On the right track.*

Spuer reconciles source positions with independently reported totals. It
identifies inconsistent amounts and groups missing from either feed. Its
JSON report records the inputs, comparison rules and source rows for each
result. The bundled investment fund example uses synthetic data.

## Run the example

Use Python 3.12 and uv. From the repository root, install the locked
dependencies and run the two example CSVs. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv sync --locked
uv run --locked --offline python -m spuer examples/positions.csv examples/reported_totals.csv > report.json
```

The command writes the report and exits with status 1 because three of
the four groups need review. The group key includes the fund, date and
currency. All example rows use 30 November 2026 and EUR.

| Fund | Calculated | Reported | Result |
| --- | ---: | ---: | --- |
| DEMO-A | 1,000.00 | 1,000.00 | `matched` |
| DEMO-B | 240.00 | 250.00 | `difference` of −10.00 |
| DEMO-C | 70.00 | — | `missing_total` |
| DEMO-D | — | 0.00 | `missing_detail` |

| Exit status | Meaning |
| --- | --- |
| 0 | All groups matched. |
| 1 | At least one group needs review. The report is available. |
| 2 | The command could not read or validate the inputs. See stderr for the error. |

## Input contract

Supply two UTF-8 comma-separated files with these headers in order.

```csv
fund_id,as_of,currency,position_id,market_value
```

```csv
fund_id,as_of,currency,reported_total
```

- Identifiers preserve case and leading zeros. Use up to 64 ASCII
  letters, digits, dots, underscores or hyphens, beginning with a letter
  or digit. A position ID must be unique within its fund and date.
- Dates use `YYYY-MM-DD`. The two-decimal currencies in this example
  are EUR, GBP and USD. Spuer compares each currency separately.
- Amounts have up to ten whole digits and exactly two decimal places,
  with an optional minus sign. Spuer adds integer minor units and uses
  zero tolerance.
- Reported totals must be unique by fund, date and currency. Each file
  may contain up to 100,000 data rows and 16 MiB. Either file can contain
  only its header if the other file contains at least one data row.

## Read the report

Schema version 1 records the SHA-256 fingerprint and row count of each
input, the comparison rules and all groups in key order. Money values are
decimal strings, and missing values are JSON `null`. The difference is
the calculated total minus the reported total. Line numbers refer to
the original input files, with the header on line 1.

With the same file bytes and locked dependencies, rerunning the command
produces the same report. Retain the original files to inspect the rows
or reproduce the run. A match establishes agreement for the group total.
Offsetting errors can still leave the same total, so individual positions
need separate evidence.

## Save and retrieve runs

Use the optional PostgreSQL extra for run history. The supplied Docker
Compose configuration starts PostgreSQL on the local machine and retains
its data in a named volume. It uses disposable development credentials and
binds to loopback. Apply the schema once to a new database.

```sh
uv sync --locked --extra postgres
docker compose up --detach --wait db
docker compose exec -T db psql -U spuer -d spuer -v ON_ERROR_STOP=1 \
  < sql/001_reconciliation_history.sql
export SPUER_DATABASE_URL='postgresql://spuer:spuer@127.0.0.1:5433/spuer'
uv run --locked --offline --extra postgres python -m spuer --save \
  examples/positions.csv examples/reported_totals.csv > report.json
```

Set `SPUER_DATABASE_URL` to use an existing PostgreSQL database. Apply
the same schema there before saving. To use a different local port, set
`SPUER_POSTGRES_PORT` before starting Compose and use that port in the URL.

A successful save writes a new run ID to stderr and keeps the original
JSON and comparison exit status. Repeating the same inputs creates
another run with its own ID. PostgreSQL commits the metadata and every
group together. A database error produces a diagnostic on stderr and
exit status 3, with stdout empty.

Retrieve a report by substituting the saved UUID for `RUN_ID`.

```sh
uv run --locked --offline --extra postgres python -m spuer.history RUN_ID
```

Retrieval writes the original JSON and exits with status 0 when it finds
the run. An unknown run or database error gives exit status 3. Run IDs and
save times live in PostgreSQL separately from the report. Keep the two
source files to inspect individual rows.

## Query saved discrepancies

Apply the report migration once after the history schema.

```sh
docker compose exec -T db psql -U spuer -d spuer -v ON_ERROR_STOP=1 \
  < sql/002_reconciliation_group_results.sql
docker compose exec db psql -U spuer -d spuer --pset=null=NULL
```

In `psql`, find amount differences for one fund, reporting date and
currency across saved runs.

```sql
SELECT run_id, saved_at, fund_id, as_of, currency, status,
       calculated_total, reported_total, difference
FROM reconciliation_group_results
WHERE fund_id = 'DEMO-B'
  AND as_of = DATE '2026-11-30'
  AND currency = 'EUR'
  AND status = 'difference'
ORDER BY saved_at DESC, run_id;
```

Use the status filter `IN ('difference', 'missing_total', 'missing_detail')`
for all discrepant outcomes. Each row represents one group in one run.
Amounts are exact SQL numerics in the given currency. A missing side has
a SQL `NULL` amount and difference. An explicit zero remains a value.
Use the run ID to retrieve its report and inspect the source references.

## Run the offline checks

```sh
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
uv run --locked --offline python -m pytest -m 'not postgres'
```

Run the integration tests with the Compose database and PostgreSQL extra.
The tests apply the schema in a separate PostgreSQL schema per test.
The database user needs permission to create schemas.

```sh
SPUER_TEST_DATABASE_URL="$SPUER_DATABASE_URL" \
  uv run --locked --offline --extra postgres python -m pytest -m postgres
```
