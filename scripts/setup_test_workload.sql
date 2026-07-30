-- pg_autovacuum_advisor - test workload
-- Creates tables designed to trigger specific rules, so the advisor's
-- findings can be validated against known-bad configurations.

-- T01/T02: large table with default scale factors (needs >1M reltuples)
CREATE TABLE big_orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id int NOT NULL,
    amount numeric(10,2),
    status text,
    created_at timestamptz DEFAULT now()
);
INSERT INTO big_orders (customer_id, amount, status)
SELECT (random()*100000)::int, (random()*1000)::numeric(10,2),
       (ARRAY['new','paid','shipped'])[1 + (random()*2)::int]
FROM generate_series(1, 1_500_000);

-- T06: high dead-tuple ratio (update a third, disable autovacuum on it first
-- so the dead tuples stay put) - also triggers T11 (per-table disabled)
CREATE TABLE bloated_queue (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payload jsonb,
    processed boolean DEFAULT false
) WITH (autovacuum_enabled = false);
INSERT INTO bloated_queue (payload)
SELECT jsonb_build_object('n', g) FROM generate_series(1, 100_000) g;
UPDATE bloated_queue SET processed = true WHERE id % 3 = 0;

-- T12: per-table cost override (exempt from global balancing)
CREATE TABLE hot_table (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    val text
) WITH (autovacuum_vacuum_cost_limit = 2000);
INSERT INTO hot_table (val) SELECT md5(g::text) FROM generate_series(1, 10_000) g;

-- T13: variable-width columns → bloat estimate unreliable
-- (big_orders.status and bloated_queue.payload already cover this)

-- Refresh statistics so reltuples is accurate
ANALYZE big_orders;
ANALYZE bloated_queue;
ANALYZE hot_table;
