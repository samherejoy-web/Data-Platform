-- One JSON line for each row of the suppression lists. The last line has the number of the rows.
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
    SELECT 4, 0, json_build_object('list', 'end', 'rows',
        (SELECT count(*) FROM core.suppressions)
        + (SELECT count(*) FROM core.suppression_reversals)
        + (SELECT count(*) FROM core.account_suppressions))
)
SELECT line::text FROM lists ORDER BY part, id
