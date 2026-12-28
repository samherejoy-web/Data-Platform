-- Closes all markets after a restore without the newest lists. A market can be closed since the
-- backup, and nobody knows it from the data. Staff open the correct markets on the Markets page.
INSERT INTO core.gate_versions (gates, created_by, reason)
SELECT jsonb_set(gates, '{open}', '[]'), 'system', 'A restore without the newest lists'
FROM core.gate_versions ORDER BY id DESC LIMIT 1;
