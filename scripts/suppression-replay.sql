-- Adds the lines of suppression-export.sql to the lists. suppression_lines has one line in a row.
-- An entry never goes away here, and an entry that ended never starts again. So an old file is safe.
-- The rows were correct in their first database. The triggers would refuse a row that ended.
SET LOCAL session_replication_role = replica;

DO $$
BEGIN
    IF (SELECT (line ->> 'rows')::bigint FROM suppression_lines WHERE line ->> 'list' = 'end')
        IS DISTINCT FROM (SELECT count(*) FROM suppression_lines WHERE line ->> 'list' <> 'end')
    THEN
        RAISE EXCEPTION 'the file with the suppression lists is not complete';
    END IF;
END
$$;

CREATE TEMP TABLE new_entries ON COMMIT DROP AS
SELECT n.* FROM suppression_lines, jsonb_populate_record(
    NULL::core.suppressions, (line -> 'row') || '{"matched_at": null}') n
WHERE line ->> 'list' = 'suppressions';
CREATE TEMP TABLE new_reversals ON COMMIT DROP AS
SELECT n.* FROM suppression_lines, jsonb_populate_record(
    NULL::core.suppression_reversals, line -> 'row') n
WHERE line ->> 'list' = 'suppression_reversals';
CREATE TEMP TABLE new_own ON COMMIT DROP AS
SELECT n.* FROM suppression_lines, jsonb_populate_record(
    NULL::core.account_suppressions, (line -> 'row') || '{"matched_at": null}') n
WHERE line ->> 'list' = 'account_suppressions';
CREATE TEMP TABLE new_gates ON COMMIT DROP AS
SELECT n.* FROM suppression_lines, jsonb_populate_record(NULL::core.gate_versions, line -> 'row') n
WHERE line ->> 'list' = 'gate_versions';

DO $$
BEGIN
    IF EXISTS (SELECT FROM new_entries n JOIN core.suppressions o USING (id)
            WHERE (n.digest, n.source, n.created_at) IS DISTINCT FROM
                (o.digest, o.source, o.created_at))
        OR EXISTS (SELECT FROM new_reversals n JOIN core.suppression_reversals o USING (id)
            WHERE (n.entry_id, n.created_at) IS DISTINCT FROM (o.entry_id, o.created_at))
        OR EXISTS (SELECT FROM new_own n JOIN core.account_suppressions o USING (id)
            WHERE (n.digest, n.account_id, n.created_at) IS DISTINCT FROM
                (o.digest, o.account_id, o.created_at))
        OR EXISTS (SELECT FROM new_gates n JOIN core.gate_versions o USING (id)
            WHERE (n.gates, n.created_at) IS DISTINCT FROM (o.gates, o.created_at))
    THEN
        RAISE EXCEPTION 'the file and the backup have a different history';
    END IF;
END
$$;

-- An entry that ended first makes room for a new entry with the same value.
UPDATE core.suppressions o SET reversal_id = n.reversal_id, matched_at = NULL
FROM new_entries n WHERE n.id = o.id AND o.reversal_id IS NULL AND n.reversal_id IS NOT NULL;
INSERT INTO core.suppressions OVERRIDING SYSTEM VALUE
SELECT * FROM new_entries ORDER BY id ON CONFLICT (id) DO NOTHING;

UPDATE core.suppression_reversals o SET status = n.status, apply_after = n.apply_after,
    decided_by = n.decided_by, decided_at = n.decided_at
FROM new_reversals n WHERE n.id = o.id AND o.status = 'waiting'
    AND (n.status <> 'waiting' OR n.apply_after IS NULL);
INSERT INTO core.suppression_reversals OVERRIDING SYSTEM VALUE
SELECT * FROM new_reversals ORDER BY id ON CONFLICT (id) DO NOTHING;

UPDATE core.account_suppressions o SET removed_at = n.removed_at, removed_by = n.removed_by,
    matched_at = NULL
FROM new_own n WHERE n.id = o.id AND o.removed_at IS NULL AND n.removed_at IS NOT NULL;
INSERT INTO core.account_suppressions OVERRIDING SYSTEM VALUE
SELECT * FROM new_own ORDER BY id ON CONFLICT (id) DO NOTHING;

-- The newest version is the active one. So a market that closed after the backup stays closed.
INSERT INTO core.gate_versions OVERRIDING SYSTEM VALUE
SELECT * FROM new_gates ORDER BY id ON CONFLICT (id) DO NOTHING;

SELECT setval(pg_get_serial_sequence('core.suppressions', 'id'), max(id))
FROM core.suppressions HAVING max(id) IS NOT NULL;
SELECT setval(pg_get_serial_sequence('core.suppression_reversals', 'id'), max(id))
FROM core.suppression_reversals HAVING max(id) IS NOT NULL;
SELECT setval(pg_get_serial_sequence('core.account_suppressions', 'id'), max(id))
FROM core.account_suppressions HAVING max(id) IS NOT NULL;
SELECT setval(pg_get_serial_sequence('core.gate_versions', 'id'), max(id))
FROM core.gate_versions HAVING max(id) IS NOT NULL;
