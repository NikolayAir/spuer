BEGIN;

CREATE VIEW reconciliation_group_results AS
SELECT
    run.run_id,
    run.saved_at,
    result.fund_id,
    result.as_of,
    result.currency,
    result.status,
    result.calculated_total,
    result.reported_total,
    result.difference
FROM reconciliation_runs AS run
JOIN reconciliation_groups AS stored USING (run_id)
CROSS JOIN LATERAL jsonb_to_record(stored.result) AS result (
    fund_id text,
    as_of date,
    currency text,
    status text,
    calculated_total numeric,
    reported_total numeric,
    difference numeric
);

COMMIT;
