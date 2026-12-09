-- Extra objects for the 2026-12 campaign (on top of table_zoo.sql)
-- Mixed-case + space identifier: fixes.sql must quote it correctly.
CREATE TABLE zoo."Mixed Case" (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    v text
) WITH (autovacuum_enabled = false);
INSERT INTO zoo."Mixed Case" (v) SELECT md5(g::text) FROM generate_series(1, 100000) g;
UPDATE zoo."Mixed Case" SET v = v || 'x' WHERE id % 2 = 0;
ANALYZE zoo."Mixed Case";
