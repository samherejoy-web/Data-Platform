-- One JSON line for each row of the suppression lists and of the market gates. The last line has the number of the rows.
WITH lists AS (
    SELECT 1 AS part, id, json_build_object('list', 'suppressions', 'row', to_jsonb(s)) AS line
    FROM core.suppressions s
    UNION ALL
    SELECT 2, id, json_build_object('list', 'suppression_reversals', 'row', to_jsonb(r))
    FROM core.suppression_reversals r
    UNION ALL
    SELECT 3, id, json_build_object('list', 'account_suppressions', 'row', to_jsonb(a))
    FROM core.account_suppressions a
    UNION ALL
    SELECT 4, id, json_build_object('list', 'gate_versions', 'row', to_jsonb(g))
    FROM core.gate_versions g
    UNION ALL
    SELECT 5, 0, json_build_object('list', 'end', 'rows',
        (SELECT count(*) FROM core.suppressions)
        + (SELECT count(*) FROM core.suppression_reversals)
        + (SELECT count(*) FROM core.account_suppressions)
        + (SELECT count(*) FROM core.gate_versions))
)
SELECT line::text FROM lists ORDER BY part, id
