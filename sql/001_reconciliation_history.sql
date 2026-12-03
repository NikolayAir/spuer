BEGIN;

CREATE TABLE reconciliation_runs (
    run_id uuid PRIMARY KEY,
    saved_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    metadata jsonb NOT NULL CHECK (jsonb_typeof(metadata) = 'object')
);

CREATE TABLE reconciliation_groups (
    run_id uuid NOT NULL REFERENCES reconciliation_runs (run_id),
    group_number integer NOT NULL CHECK (group_number > 0),
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    PRIMARY KEY (run_id, group_number)
);

COMMIT;
