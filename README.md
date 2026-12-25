# Spuer

*Op der richteger Spuer.* — *On the right track.*

Spuer sums source positions by fund, reporting date and currency and compares each sum with the independently reported total for the same key. The JSON report shows amount differences and groups missing from either input. It records input fingerprints, comparison rules and references to the original rows. The bundled investment fund example uses synthetic data.

## Run the example

With Python 3.12 and [uv installed](https://docs.astral.sh/uv/getting-started/installation/), run these commands from the repository root to reconcile the bundled CSVs.

```sh
uv sync --locked
uv run --locked --offline python -m spuer examples/positions.csv examples/reported_totals.csv > report.json
```

The command writes the report and exits with status 1 because three of the four groups need review. The example uses 30 November 2026 and EUR.

| Fund | Calculated | Reported | Result |
| --- | ---: | ---: | --- |
| DEMO-A | 1,000.00 | 1,000.00 | `matched` |
| DEMO-B | 240.00 | 250.00 | `difference` of −10.00 |
| DEMO-C | 70.00 | — | `missing_total` |
| DEMO-D | — | 0.00 | `missing_detail` |

| Exit status | Meaning |
| --- | --- |
| 0 | The command wrote the report after all groups matched or after retrieving a saved run. `--help` also returns 0. |
| 1 | The command wrote the reconciliation report. At least one group has an amount difference, a missing total or missing positions. |
| 2 | The command rejected its arguments or could not read or validate the input CSVs. |
| 3 | The requested save or retrieval failed. |
| 4 | The command could not write or flush its JSON report to stdout. |

Exit statuses 2–4 include a diagnostic on stderr. Statuses 2 and 3 leave stdout empty. Status 4 can leave partial JSON on stdout. If the reconciliation command commits a run with `--save` before report output fails, the diagnostic includes the run ID so the caller can retrieve the report.

## Input contract

Supply two UTF-8 comma-separated files with these headers in order.
Each file may start with a UTF-8 byte order mark.

```csv
fund_id,as_of,currency,position_id,market_value
```

```csv
fund_id,as_of,currency,reported_total
```

- Identifiers preserve case and leading zeros. Use up to 64 ASCII
  letters, digits, dots, underscores or hyphens, beginning with a letter
  or digit. A position ID must be unique within its fund and date.
- Dates use `YYYY-MM-DD`. Spuer accepts EUR, GBP and USD and compares each currency separately.
- Amounts have exactly two decimal places and an optional minus sign. The whole part is either `0` or one to ten digits beginning with a non-zero digit. Spuer adds integer minor units and uses zero tolerance.
- Reported totals must be unique by fund, date and currency. Each file
  may contain up to 100,000 data rows and 16 MiB. Either file can contain
  only its header if the other file contains at least one data row.

Row diagnostics identify the first physical line of a rejected record.
Invalid UTF-8 diagnostics identify the byte in the original file.

## Read the report

Schema version 1 records the SHA-256 fingerprint and row count of each input, the comparison rules and all groups in key order. The fingerprint includes the byte order mark when present. Money values are decimal strings, and missing values are JSON `null`. The difference is the calculated total minus the reported total.

Each group records the line numbers and position IDs of contributing positions and the reported total's line number when present. Line numbers refer to the original CSVs, with the header on line 1.

With the same file bytes and locked dependencies, rerunning the command
produces the same report. Retain the original files to inspect the rows
or reproduce the run. A match establishes agreement for the group total.
Offsetting errors can still leave the same total, so individual positions
need separate evidence.

## Save and retrieve runs

Use the optional PostgreSQL extra for run history. The supplied Docker Compose configuration runs PostgreSQL 18 on the local machine and retains its data in a named volume. It uses disposable development credentials and binds to loopback. Apply the schema once to a new database.

```sh
uv sync --locked --extra postgres
docker compose up --detach --wait db
docker compose exec -T db psql -U spuer -d spuer -v ON_ERROR_STOP=1 \
  < sql/001_reconciliation_history.sql
export SPUER_DATABASE_URL='postgresql://spuer:spuer@127.0.0.1:5433/spuer'
uv run --locked --offline --extra postgres python -m spuer --save \
  examples/positions.csv examples/reported_totals.csv > report.json
```

Set `SPUER_DATABASE_URL` to use an existing PostgreSQL database. It
accepts `postgresql://` and `postgres://` URIs and libpq keyword/value
connection strings. Include a database name (`dbname`), a named service
(`service`), or at least one host, host address or port. Use `service=name`
to select a profile from a libpq service file. A host in the connection
string suppresses inherited `hostaddr` from a service file or
`PGHOSTADDR`. Include `hostaddr` in the string to set an address
explicitly.
Empty target settings, credentials and client options alone give a
configuration error. [libpq connection strings](https://www.postgresql.org/docs/18/libpq-connect.html#LIBPQ-CONNSTRING)

For a service selected by `service` or `PGSERVICE`, Spuer rejects non-empty
`PGHOST`, `PGHOSTADDR` or `PGPORT` settings unless the connection string
overrides them. Use the profile or the connection string for the endpoint.
Conflicting configurations exit with status 3 before connecting. When
using `PGSERVICE`, the connection string still needs an explicit target
such as `dbname`. Partial targets without a service can use endpoint
defaults from the environment. Other libpq defaults still apply.

Apply the same schema to the selected database before saving. For a
different local port, set `SPUER_POSTGRES_PORT` before starting Compose
and use that port in the URL.
Use `--save` to write the history tables from validated CSV input.
Direct SQL inserts, updates and deletions of history rows are outside
the storage contract. Retrieval and SQL queries expect the report schema
and field values written by Spuer.

PostgreSQL commits the report metadata and every group together before the command writes JSON. Repeating the same inputs creates another run with its own ID. When report output succeeds, the command prints the run ID on stderr and returns the comparison status.

Retrieve a report by substituting the saved UUID for `RUN_ID`.

```sh
uv run --locked --offline --extra postgres python -m spuer.history RUN_ID
```

Retrieval requires a saved run and a non-empty set of groups whose count matches the report summary. It writes the original JSON in stored group order and trusts the saved field values and provenance. An unknown run, an inconsistent group count or a database error gives exit status 3. Run IDs and save times live in PostgreSQL separately from the JSON report.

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

## Review saved runs in the browser

The optional workspace lists saved runs by save time and run ID. Open a run from the history or enter its full ID. The run summary shows all saved outcome counts. **All groups** and **Needs review** page through the exact calculated and reported amounts and their signed differences. **Needs review** includes amount differences, missing reported totals and missing source positions. History shows 25 runs per page and new saves can shift the contents of later pages. Each results page shows up to 50 groups from the selected run.

Prepare the database with `sql/001_reconciliation_history.sql` and `sql/002_reconciliation_group_results.sql`. For a database that already stores runs but lacks the reporting view, apply the second migration. Create a separate reader login as a PostgreSQL administrator. For the default local database and `public` schema, use the following grants in `psql` and set the password with `\password`.

```sql
CREATE ROLE spuer_reader LOGIN;
\password spuer_reader
GRANT CONNECT ON DATABASE spuer TO spuer_reader;
GRANT USAGE ON SCHEMA public TO spuer_reader;
GRANT SELECT ON public.reconciliation_runs, public.reconciliation_group_results TO spuer_reader;
```

For a different database or schema, adjust the grants and set the reader's search path to the history schema. Supply the reader password through your libpq configuration, such as a password file. Set `SPUER_DATABASE_URL` in the workspace process to the reader connection string. The application opens read-only transactions and expects the schema and grants to be in place.

```sh
uv sync --locked --extra postgres --extra web
SPUER_DATABASE_URL='postgresql://spuer_reader@127.0.0.1:5433/spuer' \
  uv run --locked --offline --extra postgres --extra web \
  uvicorn spuer.web.app:app --host 127.0.0.1 --port 8000
```

Open [the local workspace](http://127.0.0.1:8000). The CLI continues to reconcile and retrieve reports with its own database configuration.

## Run the offline checks

```sh
uv run --locked --offline ruff check .
uv run --locked --offline ruff format --check .
uv run --locked --offline python -m pytest -m 'not postgres'
```

Run the integration tests with the Compose database and PostgreSQL extra.
The tests apply the schema in a separate PostgreSQL schema per test.
The database user needs permission to create schemas. The test connection
keeps its libpq session options and sets the search path to that schema.

```sh
SPUER_TEST_DATABASE_URL='postgresql://spuer:spuer@127.0.0.1:5433/spuer' \
  uv run --locked --offline --extra postgres python -m pytest -m 'postgres and not web'
```

Run the web integration tests against a disposable PostgreSQL instance using a test account that can create roles and schemas. The checkout needs the `v0.1.0` commit so the tests can save a run with the released CLI.

```sh
uv sync --locked --extra postgres --extra web --group web-tests
SPUER_TEST_DATABASE_URL='postgresql://spuer:spuer@127.0.0.1:5433/spuer' \
  uv run --locked --offline --extra postgres --extra web --group web-tests \
  python -m pytest -m 'web and not browser'
```

For the browser regression, make Node.js and the Playwright package available locally and install its Chromium and WebKit browsers. Set `NODE_PATH` to the directory containing the Playwright package if it is installed outside this repository. Use the same disposable PostgreSQL instance. The test prepares the runs and starts a loopback workspace with a temporary reader. Set `SPUER_BROWSER_SCREENSHOTS` to a directory to record screenshots.

```sh
SPUER_TEST_DATABASE_URL='postgresql://spuer:spuer@127.0.0.1:5433/spuer' \
  uv run --locked --offline --extra postgres --extra web --group web-tests \
  python -m pytest -m browser
```
