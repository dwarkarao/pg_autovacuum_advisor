-- pg_autovacuum_advisor test campaign: "table zoo"
-- A varied set of tables and indexes designed to exercise every rule.
-- Works on PG13 through PG18. Run as a user with CREATE on the database.
--
-- Table inventory and the rules each is designed to exercise:
--
--  zoo.heavy_bloat        50% dead tuples, autovacuum off  -> T06, T07, T11
--  zoo.light_bloat        ~5% dead tuples                  -> should stay clean
--  zoo.hot_dml            frequent small UPDATEs           -> T01/T02 (large + default sf)
--  zoo.cold_archive       loaded once, never touched       -> should stay clean (no false T07)
--  zoo.insert_only        append-only, no updates          -> T03/T10 (insert vacuum)
--  zoo.md5_indexed        expression indexes (md5, lower)  -> T13 (bloat estimate unreliable)
--  zoo.queue_pattern      per-table cost override          -> T12
--  zoo.wide_jsonb         wide variable-width rows         -> T13, WAL-heavy updates
--  zoo.parted (4 parts)   partitioned, per-partition churn -> partition awareness
--  zoo.tiny_lookup        50 rows                          -> must never trigger anything
--  zoo.tuned_hot_dml      same churn as hot_dml but with per-table tuned settings
--                                                          -> effective-value resolution:
--                                                             T01/T02 must NOT fire here

DROP SCHEMA IF EXISTS zoo CASCADE;
CREATE SCHEMA zoo;

-- 1. HEAVY BLOAT: autovacuum disabled so dead tuples persist; half the rows updated
CREATE TABLE zoo.heavy_bloat (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payload text,
    updated_at timestamptz DEFAULT now()
) WITH (autovacuum_enabled = false);
INSERT INTO zoo.heavy_bloat (payload)
SELECT repeat(md5(g::text), 4) FROM generate_series(1, 200000) g;
UPDATE zoo.heavy_bloat SET payload = repeat(md5(id::text || 'x'), 4) WHERE id % 2 = 0;

-- 2. LIGHT BLOAT: small update fraction, autovacuum left on
CREATE TABLE zoo.light_bloat (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    val numeric(12,2)
);
INSERT INTO zoo.light_bloat (val)
SELECT (random()*10000)::numeric(12,2) FROM generate_series(1, 300000);
UPDATE zoo.light_bloat SET val = val + 1 WHERE id % 20 = 0;  -- 5%

-- 3. HOT DML: large table, default settings, sustained update churn
CREATE TABLE zoo.hot_dml (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id int NOT NULL,
    balance numeric(14,2) DEFAULT 0,
    status text DEFAULT 'active',
    touched_at timestamptz DEFAULT now()
);
CREATE INDEX hot_dml_account_idx ON zoo.hot_dml (account_id);
INSERT INTO zoo.hot_dml (account_id, balance)
SELECT (random()*50000)::int, (random()*100000)::numeric(14,2)
FROM generate_series(1, 1200000);
-- churn: three update waves against different slices
UPDATE zoo.hot_dml SET balance = balance + 10, touched_at = now() WHERE id % 7 = 0;
UPDATE zoo.hot_dml SET status = 'flagged' WHERE id % 13 = 0;
UPDATE zoo.hot_dml SET balance = balance - 5 WHERE account_id % 11 = 0;

-- 4. COLD ARCHIVE: bulk-loaded once, then untouched (vacuumed at load time)
CREATE TABLE zoo.cold_archive (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_date date,
    details text
);
INSERT INTO zoo.cold_archive (event_date, details)
SELECT current_date - (g % 365), md5(g::text)
FROM generate_series(1, 400000) g;
VACUUM ANALYZE zoo.cold_archive;

-- 5. INSERT ONLY: append-only pattern (metrics/log style)
CREATE TABLE zoo.insert_only (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    metric text,
    reading double precision,
    at timestamptz DEFAULT now()
);
INSERT INTO zoo.insert_only (metric, reading)
SELECT 'sensor_' || (g % 100), random() * 100
FROM generate_series(1, 1500000) g;

-- 6. MD5 / EXPRESSION INDEXES: functional indexes make bloat estimation unreliable
CREATE TABLE zoo.md5_indexed (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email text,
    document text
);
INSERT INTO zoo.md5_indexed (email, document)
SELECT 'user' || g || '@example.com', md5(g::text) || md5((g*2)::text)
FROM generate_series(1, 150000) g;
CREATE INDEX md5_indexed_email_hash ON zoo.md5_indexed (md5(email));
CREATE INDEX md5_indexed_email_lower ON zoo.md5_indexed (lower(email));
UPDATE zoo.md5_indexed SET email = 'moved' || id || '@example.org' WHERE id % 4 = 0;

-- 7. QUEUE PATTERN: per-table cost override (exempt from global balancing)
CREATE TABLE zoo.queue_pattern (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job jsonb,
    done boolean DEFAULT false
) WITH (autovacuum_vacuum_cost_limit = 2000, autovacuum_vacuum_cost_delay = 1);
INSERT INTO zoo.queue_pattern (job)
SELECT jsonb_build_object('n', g, 'kind', 'test') FROM generate_series(1, 80000) g;
UPDATE zoo.queue_pattern SET done = true WHERE id % 3 <> 0;
DELETE FROM zoo.queue_pattern WHERE done AND id % 2 = 0;

-- 8. WIDE JSONB: wide variable-width rows; updates rewrite whole rows (WAL-heavy)
CREATE TABLE zoo.wide_jsonb (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    doc jsonb
);
INSERT INTO zoo.wide_jsonb (doc)
SELECT jsonb_build_object(
    'k1', md5(g::text), 'k2', repeat(md5((g+1)::text), 8),
    'nested', jsonb_build_object('a', g, 'b', md5((g*3)::text))
)
FROM generate_series(1, 100000) g;
UPDATE zoo.wide_jsonb SET doc = doc || '{"touched": true}'::jsonb WHERE id % 5 = 0;

-- 9. PARTITIONED: churn concentrated in one partition
CREATE TABLE zoo.parted (
    id bigint,
    region int NOT NULL,
    amount numeric(10,2)
) PARTITION BY LIST (region);
CREATE TABLE zoo.parted_r1 PARTITION OF zoo.parted FOR VALUES IN (1);
CREATE TABLE zoo.parted_r2 PARTITION OF zoo.parted FOR VALUES IN (2);
CREATE TABLE zoo.parted_r3 PARTITION OF zoo.parted FOR VALUES IN (3);
CREATE TABLE zoo.parted_r4 PARTITION OF zoo.parted FOR VALUES IN (4);
INSERT INTO zoo.parted (id, region, amount)
SELECT g, 1 + (g % 4), (random()*500)::numeric(10,2)
FROM generate_series(1, 600000) g;
-- churn only region 1
UPDATE zoo.parted SET amount = amount + 1 WHERE region = 1 AND id % 3 = 0;

-- 10. TINY LOOKUP: must never trigger any rule
CREATE TABLE zoo.tiny_lookup (
    code text PRIMARY KEY,
    label text
);
INSERT INTO zoo.tiny_lookup
SELECT 'C' || g, 'Label ' || g FROM generate_series(1, 50) g;

-- 11. TUNED HOT DML: identical churn profile to hot_dml, but per-table settings
--     already tuned. The advisor must resolve effective values and stay quiet
--     on T01/T02 for this table.
CREATE TABLE zoo.tuned_hot_dml (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id int NOT NULL,
    balance numeric(14,2) DEFAULT 0,
    status text DEFAULT 'active'
) WITH (
    autovacuum_vacuum_scale_factor = 0.01,
    autovacuum_analyze_scale_factor = 0.01,
    autovacuum_vacuum_insert_scale_factor = 0.01
);
CREATE INDEX tuned_hot_dml_account_idx ON zoo.tuned_hot_dml (account_id);
INSERT INTO zoo.tuned_hot_dml (account_id, balance)
SELECT (random()*50000)::int, (random()*100000)::numeric(14,2)
FROM generate_series(1, 1200000);
UPDATE zoo.tuned_hot_dml SET balance = balance + 10 WHERE id % 7 = 0;
UPDATE zoo.tuned_hot_dml SET status = 'flagged' WHERE id % 13 = 0;

-- Make reltuples/relpages accurate for the advisor's size-based gates
ANALYZE zoo.heavy_bloat;
ANALYZE zoo.light_bloat;
ANALYZE zoo.hot_dml;
ANALYZE zoo.insert_only;
ANALYZE zoo.md5_indexed;
ANALYZE zoo.queue_pattern;
ANALYZE zoo.wide_jsonb;
ANALYZE zoo.parted_r1;
ANALYZE zoo.parted_r2;
ANALYZE zoo.parted_r3;
ANALYZE zoo.parted_r4;
ANALYZE zoo.tiny_lookup;
ANALYZE zoo.tuned_hot_dml;
