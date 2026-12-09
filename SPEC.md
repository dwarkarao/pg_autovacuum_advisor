# pg_autovacuum_advisor - Complete Specification v2

A standalone PostgreSQL tool that connects to a live database, collects
autovacuum-related data via read-only queries, and produces findings +
ready-to-run SQL fixes using a purely static, deterministic rule engine.

---

## PART 1 - ARCHITECTURE OVERVIEW

### Philosophy

Autovacuum tuning has 4 pillars (framework discussed on postgres.fm autovacuum episode):

| Pillar | Controls | Key Parameters |
|--------|----------|----------------|
| **Workers** | Parallelism of garbage collection | `autovacuum_max_workers` |
| **Frequency** | How often vacuum visits tables | Scale factors + thresholds + naptime |
| **Throttling** | I/O budget per unit time | cost_limit + cost_delay |
| **Memory** | Per-worker memory budget | `autovacuum_work_mem`, `maintenance_work_mem` |

Plus one cross-cutting concern:

| Concern | Why |
|---------|-----|
| **Blockers** | Tuning is pointless if xmin horizon is held back |

The tool evaluates rules across all 5 areas, calculates derived metrics
(effective throughput, per-worker budget), and produces actionable findings.

### Constraints

- ALL queries are read-only (no INSERT, UPDATE, CREATE, DROP, LOCK)
- Requires `pg_monitor` role - never superuser
- Works on PostgreSQL 11 through 19 (version-gated rules)
- Every recommendation cites: PG docs URL OR explicit "community heuristic" with named source
- Never presents community heuristics as official PG recommendations
- Labels derived calculations clearly (e.g., "estimated effective throughput")

---

## PART 2 - DATA COLLECTION (read-only SQL)

All queries run against the connected database. Each query has a label,
the SQL, and notes on version compatibility.

### Q01: Server Version

```sql
SELECT current_setting('server_version_num')::int AS version_num,
       current_setting('server_version') AS version_string;
```

Used to gate every version-specific rule. Must run first.

### Q02: Global Autovacuum & Vacuum GUCs

```sql
SELECT name, setting, unit, boot_val, reset_val, source, context
FROM pg_settings
WHERE name LIKE '%autovacuum%'
   OR name LIKE '%vacuum%'
   OR name IN (
     'maintenance_work_mem',
     'shared_buffers',
     'track_counts'
   );
```

Notes:
- `context` tells us if restart required (postmaster) vs reload (sighup)
- `source` tells us if value was explicitly changed or is still default
- Captures ALL vacuum-related params including freezing, failsafe, buffer usage

### Q03: Per-Table Vacuum Statistics

```sql
SELECT
  schemaname, relname,
  n_live_tup, n_dead_tup,
  n_ins_since_vacuum,           -- PG13+ only, NULL on older
  n_mod_since_analyze,
  last_autovacuum, last_autoanalyze,
  last_vacuum, last_analyze,
  autovacuum_count, autoanalyze_count,
  vacuum_count, analyze_count
FROM pg_stat_user_tables;
```

### Q04: Per-Table Storage Parameter Overrides

```sql
SELECT
  n.nspname AS schemaname,
  c.relname,
  unnest(c.reloptions) AS option
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND c.reloptions IS NOT NULL
  AND n.nspname NOT IN ('pg_catalog','information_schema');
```

Alternative (structured):
```sql
SELECT
  n.nspname AS schemaname,
  c.relname,
  (pg_options_to_table(c.reloptions)).*
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND c.reloptions IS NOT NULL
  AND n.nspname NOT IN ('pg_catalog','information_schema');
```

### Q05: Table Sizes and Column Type Flags

```sql
SELECT
  n.nspname AS schemaname,
  c.relname,
  c.reltuples::bigint AS reltuples,
  c.relpages,
  pg_relation_size(c.oid) AS table_bytes,
  pg_total_relation_size(c.oid) AS total_bytes,
  EXISTS (
    SELECT 1 FROM pg_attribute a
    JOIN pg_type t ON t.oid = a.atttypid
    WHERE a.attrelid = c.oid
      AND a.attnum > 0
      AND NOT a.attisdropped
      AND t.typname IN ('json','jsonb','text','bytea','xml','hstore')
  ) AS has_variable_width_cols,
  EXISTS (
    SELECT 1 FROM pg_index i
    WHERE i.indrelid = c.oid
      AND i.indexprs IS NOT NULL
  ) AS has_expression_indexes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog','information_schema');
```

### Q06: Currently Running Vacuums

```sql
SELECT pid, relid::regclass AS table_name, phase,
       heap_blks_scanned, heap_blks_total,
       index_vacuum_count,
       now() - a.xact_start AS duration
FROM pg_stat_progress_vacuum v
JOIN pg_stat_activity a USING (pid);
```

### Q07: Wraparound Danger

```sql
SELECT
  n.nspname AS schemaname,
  c.relname,
  age(c.relfrozenxid) AS xid_age,
  mxid_age(c.relminmxid) AS mxid_age,
  c.reltuples::bigint,
  pg_relation_size(c.oid) AS table_bytes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog','information_schema')
ORDER BY age(c.relfrozenxid) DESC;
```

### Q08: Database Count (cluster-wide)

```sql
SELECT count(*) AS database_count
FROM pg_database
WHERE datallowconn AND NOT datistemplate;
```

### Q09: xmin Horizon Blockers

```sql
-- Longest-running transactions / idle-in-transaction
SELECT pid, state, backend_type,
       age(backend_xmin) AS xmin_age,
       age(backend_xid) AS xid_age,
       now() - xact_start AS xact_duration,
       now() - state_change AS state_duration,
       left(query, 100) AS query_preview
FROM pg_stat_activity
WHERE backend_xmin IS NOT NULL
   OR backend_xid IS NOT NULL
ORDER BY age(COALESCE(backend_xmin, backend_xid)) DESC
LIMIT 20;
```

### Q10: Prepared Transactions

```sql
SELECT gid, prepared, owner,
       age(transaction) AS xid_age,
       now() - prepared AS prepared_duration
FROM pg_prepared_xacts
ORDER BY age(transaction) DESC;
```

### Q11: Replication Slots

```sql
SELECT slot_name, slot_type, active, database,
       age(xmin) AS slot_xmin_age,
       age(catalog_xmin) AS slot_catalog_xmin_age
FROM pg_replication_slots
ORDER BY COALESCE(age(xmin), age(catalog_xmin)) DESC NULLS LAST;
```

### Q12: Partitioned Table Detection

```sql
SELECT
  pn.nspname AS parent_schema,
  pc.relname AS parent_table,
  count(*) AS partition_count,
  sum(cc.reltuples::bigint) AS total_tuples,
  sum(pg_relation_size(cc.oid)) AS total_bytes
FROM pg_inherits i
JOIN pg_class pc ON pc.oid = i.inhparent
JOIN pg_class cc ON cc.oid = i.inhrelid
JOIN pg_namespace pn ON pn.oid = pc.relnamespace
WHERE pn.nspname NOT IN ('pg_catalog','information_schema')
GROUP BY pn.nspname, pc.relname;
```

### Q13: Index Count Per Table

```sql
SELECT
  n.nspname AS schemaname,
  c.relname,
  count(i.indexrelid) AS index_count,
  sum(pg_relation_size(i.indexrelid)) AS total_index_bytes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_index i ON i.indrelid = c.oid
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog','information_schema')
GROUP BY n.nspname, c.relname;
```

Notes: Index count affects vacuum duration. More indexes = longer index
vacuum phases. Important context for throttling recommendations.

### Q14: Total Table Count

```sql
SELECT count(*) AS table_count
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog','information_schema');
```

---

## PART 3 - DERIVED METRICS (calculated, not queried)

These are computed from collected data before rule evaluation.

### M01: Effective Cost Limit

```
IF autovacuum_vacuum_cost_limit != -1:
    effective_cost_limit = autovacuum_vacuum_cost_limit
ELSE:
    effective_cost_limit = vacuum_cost_limit
```

### M02: Effective Cost Delay

```
IF autovacuum_vacuum_cost_delay != -1:
    effective_cost_delay = autovacuum_vacuum_cost_delay
ELSE:
    effective_cost_delay = vacuum_cost_delay
```

### M03: Per-Worker Cost Budget

```
per_worker_budget = effective_cost_limit / autovacuum_max_workers
```

Note: Workers processing tables with per-table cost overrides are exempt
from this sharing and operate independently.
Source: PG docs, confirmed by enterprisedb.com/blog/autovacuum-tuning-basics, Microsoft Azure docs.

### M04: Effective Read Throughput (all workers combined)

```
pages_per_cycle = effective_cost_limit / vacuum_cost_page_miss
cycles_per_second = 1000 / effective_cost_delay_ms
pages_per_second = pages_per_cycle * cycles_per_second
read_throughput_MB_s = pages_per_second * 8192 / (1024 * 1024)
```

Example with defaults (PG14+): 200/2 * 1000/2 * 8192 = ~400 MB/s
Example with defaults (PG12-13): 200/10 * 1000/2 * 8192 = ~80 MB/s
Example with defaults (PG11): 200/10 * 1000/20 * 8192 = ~8 MB/s

Source: enterprisedb.com/blog/autovacuum-tuning-basics,
confirmed by postgres.fm autovacuum episode (postgres.fm autovacuum episode).

### M05: Effective Write Throughput (all workers combined)

```
dirty_pages_per_cycle = effective_cost_limit / vacuum_cost_page_dirty
cycles_per_second = 1000 / effective_cost_delay_ms
dirty_pages_per_second = dirty_pages_per_cycle * cycles_per_second
write_throughput_MB_s = dirty_pages_per_second * 8192 / (1024 * 1024)
```

### M06: Effective Per-Table Scale Factor

```
FOR each table:
  IF table has reloption 'autovacuum_vacuum_scale_factor':
      effective_vacuum_scale_factor = that value
  ELSE:
      effective_vacuum_scale_factor = global autovacuum_vacuum_scale_factor

  (same for insert_scale_factor, analyze_scale_factor)
```

### M07: Effective Vacuum Threshold Per Table

```
threshold = autovacuum_vacuum_threshold + (scale_factor * reltuples)

IF version >= 180000 AND autovacuum_vacuum_max_threshold != -1:
    threshold = MIN(threshold, autovacuum_vacuum_max_threshold)
```

### M08: Effective Work Memory

```
IF autovacuum_work_mem != -1:
    effective_work_mem = autovacuum_work_mem
ELSE:
    effective_work_mem = maintenance_work_mem
```

### M09: Maximum Potential Autovacuum Memory

```
max_av_memory = effective_work_mem * autovacuum_max_workers
```

### M10: Dead Tuple Ratio Per Table

```
dead_ratio = n_dead_tup / NULLIF(n_live_tup + n_dead_tup, 0)
```

### M11: xmin Horizon Age

```
xmin_horizon_age = MAX(
    max(age(backend_xmin)) from pg_stat_activity,
    max(age(transaction)) from pg_prepared_xacts,
    max(age(xmin), age(catalog_xmin)) from pg_replication_slots
)
```

---

## PART 4 - RULE ENGINE

### Rule Structure

Each rule has:
- **id**: Short unique string (e.g., "G01", "T01")
- **title**: Human-readable name
- **pillar**: WORKERS | FREQUENCY | THROTTLING | MEMORY | BLOCKERS | SAFETY
- **severity**: CRITICAL | WARNING | INFO
- **applies_to**: GLOBAL | TABLE
- **pg_min / pg_max**: Version range (version_num integer, 0 = no bound)
- **condition**: Exact boolean expression over collected/derived data
- **source**: PG docs URL, or "community heuristic" + named attribution
- **message**: Plain-English explanation with interpolated values
- **fix**: Ready-to-run SQL, or null if no safe automated fix exists
- **caveats**: Optional notes about when this advice might not apply

### Version Ranges (for reference)

| Version | version_num |
|---------|-------------|
| PG11    | 110000      |
| PG12    | 120000      |
| PG13    | 130000      |
| PG14    | 140000      |
| PG15    | 150000      |
| PG16    | 160000      |
| PG17    | 170000      |
| PG18    | 180000      |

---

## RULE CATALOGUE

### =======================================
### PILLAR 1: WORKERS
### =======================================

#### RULE G01: AUTOVACUUM_DISABLED

| Field | Value |
|-------|-------|
| pillar | SAFETY |
| severity | CRITICAL |
| pg_min/max | 0 / 0 |
| condition | `autovacuum = 'off'` |
| source | https://www.postgresql.org/docs/current/runtime-config-autovacuum.html |
| message | "Autovacuum is disabled globally. PostgreSQL will not automatically clean dead tuples. Bloat will grow unbounded and transaction ID wraparound is inevitable without manual VACUUM. Note: anti-wraparound vacuum still runs regardless, but regular cleanup does not." |
| fix | `ALTER SYSTEM SET autovacuum = on; SELECT pg_reload_conf();` |

#### RULE G02: MAX_WORKERS_LOW_FOR_CPU

| Field | Value |
|-------|-------|
| pillar | WORKERS |
| severity | WARNING |
| pg_min/max | 0 / 0 |
| condition | `autovacuum_max_workers = 3 AND cpu_count >= 16` (if detectable) OR `autovacuum_max_workers = 3 AND table_count > 50` |
| source | community heuristic - postgres.fm autovacuum episode: "25% of vCPU count"; citusdata.com autovacuum blog post: "5 or 6 for production" |
| message | "autovacuum_max_workers=3 (default) with {table_count} tables. A single busy table can monopolize all workers. With partitioned tables, more workers enable parallel vacuum across partitions. Consider 5-8 for medium systems, or ~25% of vCPU count for large ones." |
| fix | null |
| caveats | "Requires server restart. Also increase cost_limit proportionally - see G05." |

#### RULE G03: WORKERS_HIGH_WITHOUT_COST_LIMIT_INCREASE

| Field | Value |
|-------|-------|
| pillar | WORKERS / THROTTLING |
| severity | WARNING |
| pg_min/max | 0 / 0 |
| condition | `autovacuum_max_workers > 3 AND effective_cost_limit <= 200` |
| source | community heuristic - enterprisedb.com/blog/autovacuum-tuning-basics: "The cost limit is global - shared by all running autovacuum workers. Each worker only gets a fraction"; Microsoft Azure PostgreSQL docs: "Increasing the number of autovacuum workers doesn't increase the speed of vacuum" |
| message | "autovacuum_max_workers={workers} but effective cost_limit is only {limit}. The cost budget is shared: each worker gets ~{limit/workers} cost units before sleeping. More workers without more budget = each worker runs slower. Raise cost_limit proportionally (e.g., {workers * 200})." |
| fix | `ALTER SYSTEM SET autovacuum_vacuum_cost_limit = {workers * 200}; SELECT pg_reload_conf();` |

---

### =======================================
### PILLAR 2: FREQUENCY (Scale Factors, Thresholds, Naptime)
### =======================================

#### RULE G04: NAPTIME_HIGH_MANY_DATABASES

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| pg_min/max | 0 / 0 |
| condition | `autovacuum_naptime >= 60 AND database_count > 10` |
| source | community heuristic - thebuild.com blog; PG docs: "In a large installation it may be advisable to reduce this parameter to reduce the delay in which individual databases are examined" |
| message | "With {database_count} databases, autovacuum naptime of {naptime}s means each database gets examined roughly every {naptime * database_count / autovacuum_max_workers}s. Consider lowering to 10-15s." |
| fix | `ALTER SYSTEM SET autovacuum_naptime = '10s'; SELECT pg_reload_conf();` |

#### RULE G05: NAPTIME_DEFAULT_HIGH_CHURN

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | INFO |
| pg_min/max | 0 / 0 |
| condition | `autovacuum_naptime >= 60 AND any table has n_dead_tup > 50000` |
| source | community heuristic - postgres.fm autovacuum episode: "we usually say a few seconds" |
| message | "autovacuum_naptime={naptime}s (default 60s). Tables with active churn ({count} tables have >50k dead tuples) may benefit from faster eligibility checks. Consider 10-15s for OLTP workloads." |
| fix | `ALTER SYSTEM SET autovacuum_naptime = '15s'; SELECT pg_reload_conf();` |
| caveats | "Aggressive naptime without resolving xmin horizon blockers can cause logging storms if log_autovacuum_min_duration=0" |

#### RULE G06: INSERT_VACUUM_NOT_APPLICABLE

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | INFO |
| pg_min/max | 0 / 129999 |
| condition | always true on PG < 13 |
| source | https://www.postgresql.org/docs/13/release-13.html |
| message | "Running PG {version}. autovacuum_vacuum_insert_threshold was added in PG13. Insert-only tables will NOT be auto-vacuumed for visibility map / freezing benefits. Index-only scan performance may degrade on insert-heavy tables. Upgrade to PG13+ to benefit." |
| fix | null |

#### RULE G07: INSERT_THRESHOLD_LARGE_INSERT_TABLES

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| pg_min/max | 130000 / 0 |
| condition | `autovacuum_vacuum_insert_scale_factor >= 0.1 AND any table has n_ins_since_vacuum > 500000` |
| source | https://www.postgresql.org/docs/13/runtime-config-autovacuum.html; community heuristic - postgres.fm autovacuum episode: "lower all scale factors to 1%" |
| message | "autovacuum_vacuum_insert_scale_factor={value} (default 0.2). {count} insert-heavy tables are accumulating large insert counts before vacuum maintains their visibility maps. Consider 0.01-0.05." |
| fix | `ALTER SYSTEM SET autovacuum_vacuum_insert_scale_factor = 0.01; SELECT pg_reload_conf();` |

#### RULE G08: MAX_THRESHOLD_MISSING

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | INFO |
| pg_min/max | 0 / 179999 |
| condition | always true on PG < 18 AND any table has `reltuples * effective_vacuum_scale_factor > 1000000` |
| source | https://www.postgresql.org/docs/18/runtime-config-autovacuum.html |
| message | "autovacuum_vacuum_max_threshold (PG18+) is not available on PG {version}. Table {schema}.{table} won't trigger vacuum until {calculated_threshold} dead tuples accumulate. Mitigate with per-table autovacuum_vacuum_scale_factor overrides." |
| fix | Per-table ALTER TABLE for affected tables (see table-level rules) |

#### RULE T01: VACUUM_SCALE_FACTOR_HIGH_LARGE_TABLE

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `effective_vacuum_scale_factor >= 0.1 AND reltuples > 1000000` |
| source | community heuristic - enterprisedb.com/blog/autovacuum-tuning-basics: "0.01 for large tables"; postgres.fm autovacuum episode: "1% for all scale factors in OLTP"; citusdata.com autovacuum blog post: "0.01 for large tables" |
| message | "Table {schema}.{table} has {reltuples} rows with autovacuum_vacuum_scale_factor={factor}. Vacuum won't trigger until ~{threshold} dead tuples accumulate ({factor*100}% of table). For tables >1M rows, 0.01-0.02 is recommended." |
| fix | `ALTER TABLE {schema}.{table} SET (autovacuum_vacuum_scale_factor = 0.01);` |
| caveats | "community heuristic - validate against your write rate. Very write-heavy tables may need even lower values or threshold-only approach (scale_factor=0, threshold=N)." |

#### RULE T02: ANALYZE_SCALE_FACTOR_HIGH_LARGE_TABLE

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `effective_analyze_scale_factor >= 0.05 AND reltuples > 1000000` |
| source | community heuristic - postgres.fm autovacuum episode: "lower all scale factors to 1%"; pganalyze blog |
| message | "Table {schema}.{table} has {reltuples} rows with autovacuum_analyze_scale_factor={factor}. Statistics won't refresh until ~{threshold} modifications accumulate. Stale statistics cause bad query plans. Consider 0.01." |
| fix | `ALTER TABLE {schema}.{table} SET (autovacuum_analyze_scale_factor = 0.01);` |

#### RULE T03: INSERT_SCALE_FACTOR_HIGH_LARGE_TABLE

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 130000 / 0 |
| condition | `effective_insert_scale_factor >= 0.1 AND reltuples > 1000000 AND n_ins_since_vacuum > 100000` |
| source | community heuristic - postgres.fm autovacuum episode; https://www.postgresql.org/docs/13/runtime-config-autovacuum.html |
| message | "Table {schema}.{table} has {reltuples} rows, {n_ins_since_vacuum} inserts since last vacuum, and insert_scale_factor={factor}. Visibility map is not being maintained frequently enough. Index-only scans degrade. Consider 0.01." |
| fix | `ALTER TABLE {schema}.{table} SET (autovacuum_vacuum_insert_scale_factor = 0.01);` |

---

### =======================================
### PILLAR 3: THROTTLING (Cost Delay & Limit)
### =======================================

#### RULE G09: COST_DELAY_HIGH_OLD_DEFAULT

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | WARNING |
| pg_min/max | 0 / 119999 |
| condition | `effective_cost_delay >= 20` |
| source | https://www.postgresql.org/docs/12/release-12.html - default changed from 20ms to 2ms in PG12 |
| message | "autovacuum_vacuum_cost_delay={value}ms - the pre-PG12 default calibrated for spinning disks. On SSD/NVMe this makes vacuum run ~10x slower than necessary. Effective read throughput: ~{M04} MB/s." |
| fix | `ALTER SYSTEM SET autovacuum_vacuum_cost_delay = '2ms'; SELECT pg_reload_conf();` |

#### RULE G10: COST_DELAY_ZERO_RISK

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | WARNING |
| pg_min/max | 0 / 0 |
| condition | `autovacuum_vacuum_cost_delay = 0` (explicitly set, not default) |
| source | community heuristic - ardentperf.com cost_delay write-storms post |
| message | "autovacuum_vacuum_cost_delay=0 removes ALL throttling. Autovacuum workers will consume as much I/O as available. This can cause write storms and saturate network-attached storage (EBS, etc). Consider 1-2ms instead of 0." |
| fix | `ALTER SYSTEM SET autovacuum_vacuum_cost_delay = '2ms'; SELECT pg_reload_conf();` |
| caveats | "0 may be acceptable on dedicated NVMe with no shared storage, but is risky on cloud block storage." |

#### RULE G11: COST_LIMIT_DEFAULT_LOW

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | WARNING |
| pg_min/max | 0 / 0 |
| condition | `effective_cost_limit <= 200 AND total_table_bytes > 10GB` |
| source | community heuristic - thebuild.com blog: "raising to 1000-2000 lets vacuum finish faster"; enterprisedb.com/blog/autovacuum-tuning-basics: "1000-2000 for production"; postgres.fm autovacuum episode: "raise 4-5x depending on disk capacity" |
| message | "Effective autovacuum cost_limit={limit} (default 200). Combined with {workers} workers, each gets ~{per_worker_budget} cost/cycle. Estimated total read throughput: {M04} MB/s. For {total_table_GB}GB of data, raising to 1000-2000 is recommended." |
| fix | `ALTER SYSTEM SET autovacuum_vacuum_cost_limit = 1000; SELECT pg_reload_conf();` |

#### RULE G12: COST_PAGE_MISS_OLD_DEFAULT

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | INFO |
| pg_min/max | 0 / 139999 |
| condition | `vacuum_cost_page_miss = 10` (default on PG < 14) |
| source | https://www.postgresql.org/docs/14/release-14.html - changed from 10 to 2 |
| message | "vacuum_cost_page_miss=10 (pre-PG14 default). On SSD/NVMe, disk reads are nearly as cheap as buffer hits. This over-penalizes reads, limiting vacuum throughput to ~{M04} MB/s. PG14+ defaults to 2. Consider lowering manually." |
| fix | `ALTER SYSTEM SET vacuum_cost_page_miss = 2; SELECT pg_reload_conf();` |
| caveats | "Also affects manual VACUUM cost accounting, not just autovacuum." |

#### RULE G13: EFFECTIVE_THROUGHPUT_LOW

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | WARNING |
| pg_min/max | 0 / 0 |
| condition | `M04 (read_throughput_MB_s) < 100 AND total_table_bytes > 50GB` |
| source | community heuristic - enterprisedb.com/blog/autovacuum-tuning-basics: throughput calculation formula; postgres.fm autovacuum episode: "should have several hundred MB/s at least" |
| message | "Estimated autovacuum read throughput: {M04} MB/s (shared across {workers} workers). With {total_GB}GB of table data, vacuum may never keep up with write churn. Increase by raising cost_limit to {recommended} or lowering cost_delay." |
| fix | Suggest specific cost_limit value to achieve ~400 MB/s |

---

### =======================================
### PILLAR 4: MEMORY
### =======================================

#### RULE G14: WORK_MEM_INHERITED_RISKY

| Field | Value |
|-------|-------|
| pillar | MEMORY |
| severity | WARNING |
| pg_min/max | 170000 / 0 |
| condition | `autovacuum_work_mem = -1 AND maintenance_work_mem > 1GB` |
| source | https://www.postgresql.org/docs/17/release-17.html - removed silent 1GB per-worker cap; postgres.fm autovacuum episode: "must limit memory for autovacuum in advance because... before PG17 workers silently limit themselves with 1GB" |
| message | "PG17+ removed the silent 1GB per-worker memory cap. autovacuum_work_mem=-1 inherits maintenance_work_mem={value}. With {workers} workers, worst-case memory = {M09}. Risk of OOM. Set autovacuum_work_mem explicitly." |
| fix | `ALTER SYSTEM SET autovacuum_work_mem = '512MB'; SELECT pg_reload_conf();` |
| caveats | "Adjust based on available RAM. Formula suggestion: RAM / (4 * max_workers) or 256MB-1GB typically." |

#### RULE G15: WORK_MEM_INHERITED_UNCLEAR

| Field | Value |
|-------|-------|
| pillar | MEMORY |
| severity | INFO |
| pg_min/max | 0 / 169999 |
| condition | `autovacuum_work_mem = -1` |
| source | community heuristic - postgres.fm autovacuum episode: "set it explicitly, minus 1 sucks in all senses"; postgres.fm autovacuum episode: "set it explicitly, even if you plan to keep it the same" |
| message | "autovacuum_work_mem=-1 inherits from maintenance_work_mem={value}. This coupling means changing maintenance_work_mem (e.g., for faster index builds) silently changes autovacuum memory budget. Set autovacuum_work_mem explicitly to decouple." |
| fix | `ALTER SYSTEM SET autovacuum_work_mem = '{maintenance_work_mem}'; SELECT pg_reload_conf();` |

---

### =======================================
### PILLAR 5: BLOCKERS (xmin Horizon)
### =======================================

#### RULE B01: XMIN_HORIZON_LONG_TRANSACTION

| Field | Value |
|-------|-------|
| pillar | BLOCKERS |
| severity | CRITICAL |
| pg_min/max | 0 / 0 |
| condition | `any backend_xmin with age > 1000000 AND xact_duration > '1 hour'` |
| source | https://www.postgresql.org/docs/current/routine-vacuuming.html; community heuristic - postgres.fm autovacuum episode: "if you keep those problems unresolved for hours... tuning autovacuum to run more frequently won't help" |
| message | "Long-running transaction (PID {pid}, running {duration}) is holding back the xmin horizon by {xmin_age} transactions. Vacuum CANNOT remove dead tuples newer than this, regardless of autovacuum tuning. All tables accumulate bloat while this persists." |
| fix | null |
| caveats | "Investigate the query. Consider statement_timeout or idle_in_transaction_session_timeout. Killing the session is a last resort: `SELECT pg_terminate_backend({pid});`" |

#### RULE B02: XMIN_HORIZON_IDLE_IN_TRANSACTION

| Field | Value |
|-------|-------|
| pillar | BLOCKERS |
| severity | CRITICAL |
| pg_min/max | 0 / 0 |
| condition | `state = 'idle in transaction' AND age(backend_xmin) > 500000 AND state_duration > '30 minutes'` |
| source | https://www.postgresql.org/docs/current/runtime-config-client.html#GUC-IDLE-IN-TRANSACTION-SESSION-TIMEOUT |
| message | "Session PID {pid} is idle in transaction for {duration}, holding xmin back by {xmin_age} transactions. This blocks vacuum across ALL tables. Set idle_in_transaction_session_timeout to prevent this." |
| fix | `ALTER SYSTEM SET idle_in_transaction_session_timeout = '5min'; SELECT pg_reload_conf();` |

#### RULE B03: XMIN_HORIZON_ORPHANED_PREPARED_TXN

| Field | Value |
|-------|-------|
| pillar | BLOCKERS |
| severity | CRITICAL |
| pg_min/max | 0 / 0 |
| condition | `any prepared transaction with age(transaction) > 1000000 OR prepared_duration > '1 hour'` |
| source | https://www.postgresql.org/docs/current/sql-prepare-transaction.html |
| message | "Prepared transaction '{gid}' (prepared {duration} ago, XID age {xid_age}) is blocking the xmin horizon. Vacuum cannot clean tuples behind this point. Commit or rollback immediately." |
| fix | null |
| caveats | "Manual resolution required: COMMIT PREPARED '{gid}'; or ROLLBACK PREPARED '{gid}';" |

#### RULE B04: XMIN_HORIZON_STALE_REPLICATION_SLOT

| Field | Value |
|-------|-------|
| pillar | BLOCKERS |
| severity | CRITICAL |
| pg_min/max | 0 / 0 |
| condition | `any replication slot with active=false AND (age(xmin) > 1000000 OR age(catalog_xmin) > 1000000)` |
| source | https://www.postgresql.org/docs/current/warm-standby.html#STREAMING-REPLICATION-SLOTS |
| message | "Inactive replication slot '{slot_name}' (type: {slot_type}) is holding back xmin by {xmin_age} transactions. This blocks vacuum cleanup cluster-wide. Drop if no longer needed." |
| fix | null |
| caveats | "Manual: SELECT pg_drop_replication_slot('{slot_name}'); - verify the consumer truly no longer needs it." |

---

### =======================================
### SAFETY: Wraparound & Emergencies
### =======================================

#### RULE T04: WRAPAROUND_DANGER

| Field | Value |
|-------|-------|
| pillar | SAFETY |
| severity | CRITICAL |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `xid_age > (autovacuum_freeze_max_age * 0.75)` |
| source | https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-WRAPAROUND |
| message | "Table {schema}.{table} XID age = {xid_age} ({pct}% of autovacuum_freeze_max_age={freeze_max_age}). Approaching transaction ID wraparound. At 100% anti-wraparound vacuum is forced. At ~95% the database may stop accepting writes." |
| fix | `VACUUM FREEZE {schema}.{table};` |

#### RULE T05: WRAPAROUND_EMERGENCY

| Field | Value |
|-------|-------|
| pillar | SAFETY |
| severity | CRITICAL |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `xid_age > (autovacuum_freeze_max_age * 0.9)` |
| source | https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-WRAPAROUND |
| message | "EMERGENCY: Table {schema}.{table} XID age = {xid_age} ({pct}% of freeze_max_age). Database WILL enter read-only mode at wraparound. Immediate VACUUM FREEZE required. Remove any xmin horizon blockers first." |
| fix | `VACUUM FREEZE {schema}.{table};` |

#### RULE G16: FAILSAFE_NOT_AVAILABLE

| Field | Value |
|-------|-------|
| pillar | SAFETY |
| severity | INFO |
| pg_min/max | 0 / 139999 |
| condition | always true on PG < 14 |
| source | https://www.postgresql.org/docs/14/runtime-config-resource.html |
| message | "Running PG {version}. vacuum_failsafe_age (PG14+) is not available. If anti-wraparound vacuum gets stuck (e.g., behind a cost delay), there is no automatic bypass. Monitor XID age closely." |
| fix | null |

---

### =======================================
### TABLE-LEVEL: Health Indicators
### =======================================

#### RULE T06: HIGH_DEAD_TUPLE_RATIO

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | CRITICAL |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `dead_ratio > 0.2 AND n_dead_tup > 10000` |
| source | https://www.postgresql.org/docs/current/monitoring-stats.html |
| message | "Table {schema}.{table}: {dead_pct}% dead tuples ({n_dead_tup} dead / {n_live_tup} live). This bloats the table, pollutes shared_buffers and page cache, increases WAL volume, and degrades query performance." |
| fix | `VACUUM ANALYZE {schema}.{table};` |

#### RULE T07: NEVER_VACUUMED

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `last_autovacuum IS NULL AND autovacuum_count = 0 AND reltuples > 10000` |
| source | https://www.postgresql.org/docs/current/monitoring-stats.html |
| message | "Table {schema}.{table} ({reltuples} rows) has never been auto-vacuumed. Autovacuum may be skipping it (disabled per-table, cost exhaustion, threshold never reached, or workers always occupied with other tables)." |
| fix | `VACUUM ANALYZE {schema}.{table};` |

#### RULE T08: STALE_VACUUM

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `last_autovacuum < NOW() - INTERVAL '7 days' AND n_dead_tup > 1000 AND reltuples > 10000` |
| source | community heuristic |
| message | "Table {schema}.{table}: last auto-vacuumed {last_autovacuum} ({days_ago} days ago). Currently has {n_dead_tup} dead tuples. Autovacuum may not be keeping up." |
| fix | `VACUUM ANALYZE {schema}.{table};` |

#### RULE T09: STALE_ANALYZE

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `(n_mod_since_analyze / NULLIF(reltuples, 0)) > 0.1 AND n_mod_since_analyze > 10000 AND last_autoanalyze < NOW() - INTERVAL '1 day'` |
| source | https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-STATISTICS |
| message | "Table {schema}.{table}: {n_mod_since_analyze} modifications since last analyze ({mod_pct}% of rows). Query planner statistics are stale, which may cause bad execution plans." |
| fix | `ANALYZE {schema}.{table};` |

#### RULE T10: INSERT_HEAVY_NEVER_VACUUMED

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 130000 / 0 |
| condition | `n_ins_since_vacuum > 100000 AND last_autovacuum IS NULL AND reltuples > 50000` |
| source | https://www.postgresql.org/docs/13/runtime-config-autovacuum.html; postgres.fm (postgres.fm autovacuum episode): "we need vacuum not to clean up tuples but to rebuild visibility maps" |
| message | "Table {schema}.{table}: {n_ins_since_vacuum} inserts since last vacuum, but never auto-vacuumed. The visibility map is stale - index-only scans will do unnecessary heap fetches. Insert threshold may be too high." |
| fix | `VACUUM ANALYZE {schema}.{table};` |

#### RULE T11: PER_TABLE_AUTOVACUUM_DISABLED

| Field | Value |
|-------|-------|
| pillar | SAFETY |
| severity | WARNING |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `reloptions contains 'autovacuum_enabled=false'` |
| source | https://www.postgresql.org/docs/current/sql-createtable.html#SQL-CREATETABLE-STORAGE-PARAMETERS |
| message | "Autovacuum is explicitly disabled for {schema}.{table} via storage parameters. Dead tuples and bloat accumulate unless manually managed. Only appropriate for queue tables with custom maintenance (e.g., PgQ, pgqueuer)." |
| fix | `ALTER TABLE {schema}.{table} RESET (autovacuum_enabled);` |
| caveats | "Some queue implementations (PgQ, pgqueuer) intentionally disable autovacuum. Verify before re-enabling." |

#### RULE T12: PER_TABLE_COST_LIMIT_EXEMPT

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | INFO |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `reloptions contains 'autovacuum_vacuum_cost_limit' OR reloptions contains 'autovacuum_vacuum_cost_delay'` |
| source | https://www.postgresql.org/docs/current/runtime-config-autovacuum.html; enterprisedb.com/blog/autovacuum-tuning-basics: "Workers processing tables with a custom limit are excluded from the balancing algorithm" |
| message | "Table {schema}.{table} has per-table cost settings ({setting}). Its autovacuum worker operates with an INDEPENDENT budget, exempt from global cost sharing. This can be intentional (dedicate budget to hot table) or a footgun (unbounded I/O from one table)." |
| fix | null |

#### RULE T13: BLOAT_ESTIMATE_UNRELIABLE

| Field | Value |
|-------|-------|
| pillar | FREQUENCY |
| severity | INFO |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `has_variable_width_cols = true OR has_expression_indexes = true` |
| source | internal - known limitation of pg_catalog-based bloat estimation |
| message | "Table {schema}.{table} has {reason}. Bloat estimates from pg_statistic-based queries may be inaccurate. Use pgstattuple for precise measurement." |
| fix | `SELECT * FROM pgstattuple('{schema}.{table}'); -- requires pgstattuple extension` |

#### RULE T14: LONG_RUNNING_VACUUM

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | INFO |
| applies_to | TABLE |
| pg_min/max | 0 / 0 |
| condition | `vacuum in pg_stat_progress_vacuum with duration > 1 hour AND heap_blks_scanned < heap_blks_total * 0.5` |
| source | https://www.postgresql.org/docs/current/progress-reporting.html#VACUUM-PROGRESS-REPORTING |
| message | "Table {table}: vacuum PID {pid} has been running for {duration} and is only {pct}% through the heap. Phase: {phase}. This may indicate throttling is too aggressive or the table is very large." |
| fix | null |

---

### =======================================
### VERSION-AWARENESS RULES
### =======================================

#### RULE G17: TRACK_COUNTS_DISABLED

| Field | Value |
|-------|-------|
| pillar | SAFETY |
| severity | CRITICAL |
| pg_min/max | 0 / 0 |
| condition | `track_counts = 'off'` |
| source | https://www.postgresql.org/docs/current/runtime-config-autovacuum.html - "Note that even if this parameter is disabled, the system will launch autovacuum processes if necessary to prevent transaction ID wraparound" but "the autovacuum daemon cannot access the statistics... autovacuum_naptime, cost-based delay... parameters are ignored" (paraphrased) |
| message | "track_counts is disabled. Autovacuum CANNOT determine which tables need vacuuming (it relies on pg_stat counters). Only anti-wraparound emergency vacuum will run." |
| fix | `ALTER SYSTEM SET track_counts = on; SELECT pg_reload_conf();` |

#### RULE G18: BUFFER_USAGE_LIMIT_LOW

| Field | Value |
|-------|-------|
| pillar | THROTTLING |
| severity | INFO |
| pg_min/max | 160000 / 0 |
| condition | `vacuum_buffer_usage_limit <= 256 AND any table has table_bytes > 10GB` |
| source | https://www.postgresql.org/docs/16/runtime-config-resource.html; PG17 raised default from 256kB to 2MB |
| message | "vacuum_buffer_usage_limit={value}. Large tables ({count} tables >10GB) may cause vacuum to thrash through a tiny ring buffer. PG17 raised the default to 2MB. Consider increasing for large table environments." |
| fix | `ALTER SYSTEM SET vacuum_buffer_usage_limit = '2MB'; SELECT pg_reload_conf();` |

---

## PART 5 - OUTPUT FORMAT

### Report Structure

The report is organized by pillar, then severity within each pillar.

```
=======================================================
  pg_autovacuum_advisor - Report
  Generated: {timestamp}
  PostgreSQL: {version_string} (version_num: {version_num})
  Database: {dbname}
=======================================================

-- SUMMARY ---------------------------------------------
  Tables scanned:    {n}
  Rules evaluated:   {n}
  Findings:          {critical} CRITICAL, {warning} WARNING, {info} INFO

  Effective autovacuum throughput: ~{M04} MB/s reads, ~{M05} MB/s writes
  Per-worker cost budget:          {M03} (of {effective_cost_limit} total)
  Max potential AV memory:         {M09}
  xmin horizon age:                {M11} transactions
=======================================================

-- CRITICAL --------------------------------------------

[CRITICAL] G01: Autovacuum Disabled
  autovacuum = off
  ...message...
  Source: {url}
  Fix:
    ALTER SYSTEM SET autovacuum = on;
    SELECT pg_reload_conf();

-- WARNING ---------------------------------------------

[WARNING/WORKERS] G02: Workers Low for Workload
  ...

[WARNING/FREQUENCY] T01: Vacuum Scale Factor High - {schema}.{table}
  ...

-- INFO ------------------------------------------------

[INFO/THROTTLING] G12: Cost Page Miss Old Default
  ...

-- CLEAN -----------------------------------------------

  No CRITICAL findings in: BLOCKERS
  No WARNING findings in:  MEMORY
  ...

=======================================================
```

### SQL Fix File (fixes.sql)

```sql
-- pg_autovacuum_advisor - Generated Fixes
-- Generated: {timestamp}
-- Database:  {dbname} (PG {version_string})
--
-- REVIEW BEFORE RUNNING. Not all fixes suit all workloads.
-- Fixes are ordered: CRITICAL first, then WARNING.
-- INFO-only findings do not generate fixes.
-- Rules with fix=null do not appear here.
--
-- This file is idempotent - safe to run multiple times.
--------------------------------------------------------------

-- [CRITICAL] G01: Autovacuum Disabled
-- Autovacuum is off. Dead tuples will accumulate unbounded.
ALTER SYSTEM SET autovacuum = on;
SELECT pg_reload_conf();

-- [WARNING/THROTTLING] G11: Cost Limit Default Low
-- Effective throughput ~80 MB/s for 500GB of data. Raising to 1000.
ALTER SYSTEM SET autovacuum_vacuum_cost_limit = 1000;
SELECT pg_reload_conf();

-- [WARNING/FREQUENCY] T01: Scale Factor High - public.orders
-- 50M rows, scale_factor=0.2, threshold=10M dead tuples
ALTER TABLE public.orders SET (autovacuum_vacuum_scale_factor = 0.01);

...
```

### JSON Output (--json flag)

```json
{
  "metadata": {
    "tool_version": "1.0.0",
    "generated_at": "2026-06-10T12:00:00Z",
    "pg_version_num": 160000,
    "pg_version_string": "16.4",
    "database": "mydb",
    "tables_scanned": 142,
    "rules_evaluated": 28
  },
  "derived_metrics": {
    "effective_cost_limit": 200,
    "effective_cost_delay_ms": 2,
    "per_worker_budget": 67,
    "read_throughput_mb_s": 400,
    "write_throughput_mb_s": 78,
    "max_av_memory_mb": 192,
    "xmin_horizon_age": 50234
  },
  "findings": [
    {
      "id": "G01",
      "title": "Autovacuum Disabled",
      "pillar": "SAFETY",
      "severity": "CRITICAL",
      "applies_to": "GLOBAL",
      "message": "...",
      "source": "...",
      "fix_sql": "...",
      "caveats": null
    },
    {
      "id": "T01",
      "title": "Vacuum Scale Factor High",
      "pillar": "FREQUENCY",
      "severity": "WARNING",
      "applies_to": "TABLE",
      "table": {"schema": "public", "name": "orders"},
      "context": {"reltuples": 50000000, "scale_factor": 0.2, "threshold": 10000050},
      "message": "...",
      "source": "...",
      "fix_sql": "...",
      "caveats": "community heuristic - validate against your write rate"
    }
  ],
  "clean_areas": ["MEMORY", "BLOCKERS"]
}
```

---

## PART 6 - CONSTRAINTS & SAFETY

### NEVER do:
- Write to the database (no INSERT, UPDATE, CREATE, DROP, LOCK)
- Require superuser
- Run bloat estimation queries by default (only with --bloat flag)
- Emit a recommendation without citing its source
- Apply a rule outside its pg_min/pg_max version range
- Recommend cost_delay=0 without the ardentperf.com cost_delay write-storms post caveat
- Present community heuristics as official PostgreSQL recommendations
- Generate a fix for INFO-only findings
- Generate a fix for rules where fix=null

### ALWAYS do:
- Read server version FIRST, gate every rule on it
- Calculate and display derived metrics (throughput, per-worker budget)
- Show effective value resolution path (e.g., "cost_limit=-1 → inherits vacuum_cost_limit=200")
- Label community heuristics explicitly with named attribution
- Include "no findings" per pillar when clean
- Flag T13 (unreliable bloat) before any bloat numbers
- Show the version_num range a rule applies to in verbose mode
- Warn about xmin horizon blockers BEFORE recommending throttling/frequency changes

### Graceful degradation:
- If pg_stat_activity is not accessible: skip blocker rules, note in output
- If pg_replication_slots doesn't exist (PG < 9.4): skip B04
- If n_ins_since_vacuum is NULL (PG < 13): skip insert-related table rules
- If vacuum_buffer_usage_limit doesn't exist (PG < 16): skip G18
- If any query fails: log error, continue with remaining rules

---

## PART 7 - CLI INTERFACE (proposed)

```
pg_autovacuum_advisor [OPTIONS]

Connection:
  -h, --host HOST          Database host (default: localhost)
  -p, --port PORT          Database port (default: 5432)
  -d, --dbname NAME        Database name (required)
  -U, --user USER          Database user (default: current user)
  --password               Prompt for password
  --connection-string URI  Full connection URI

Output:
  -o, --output FILE        Write report to file (default: stdout)
  --fixes FILE             Write SQL fixes to file (default: fixes.sql)
  --json                   Output JSON instead of text report
  --json-file FILE         Write JSON to file
  -v, --verbose            Show rule version ranges and calculation details
  -q, --quiet              Only show CRITICAL and WARNING (suppress INFO)

Filtering:
  --pillar PILLAR          Only evaluate rules for: workers|frequency|
                           throttling|memory|blockers|safety (repeatable)
  --severity LEVEL         Minimum severity: critical|warning|info
  --table PATTERN          Only evaluate table-level rules matching pattern
  --skip-rule ID           Skip specific rule (repeatable)

Options:
  --bloat                  Run bloat estimation queries (expensive)
  --no-fixes              Don't generate fixes.sql
  --dry-run               Show queries that would be run without connecting
  --version               Show tool version
  --list-rules            Show all rules with version ranges
```

---

## PART 8 - RULE EVALUATION ORDER

Rules must be evaluated in this order to ensure proper context:

1. **Safety first**: G01 (autovacuum disabled), G17 (track_counts)
   - If autovacuum is disabled, all frequency/throttling findings are moot
   - Still evaluate other rules but add context note

2. **Blockers**: B01-B04
   - If xmin horizon is blocked, note that tuning improvements
     won't take full effect until blockers are resolved

3. **Wraparound**: T04, T05
   - Emergency takes priority over optimization

4. **Workers**: G02, G03
5. **Throttling**: G09-G13, G18
6. **Frequency**: G04-G08, T01-T03, T06-T10
7. **Memory**: G14, G15
8. **Informational**: T12, T13, T14, G16

---

## PART 9 - MAINTENANCE GUIDE

### When a new PG major version ships:

1. Read the release notes section on autovacuum / vacuum changes
2. For each changed GUC default:
   - Set pg_max on the old "default is stale" rule to (new_version - 1)
   - Add a new rule with pg_min = new_version if the new default still needs attention
3. For each new GUC:
   - Add a rule with pg_min = introducing version
   - If the GUC has an obvious misconfiguration pattern, add a rule for it
4. For each removed GUC:
   - Set pg_max = last version it existed on affected rules
   - Remove from collection queries (with version guard)
5. Update derived metric calculations if cost formulas change
6. Update the rule catalogue in this spec
7. Add regression test cases for the new version number
8. Check ardentperf.com cost_delay write-storms post's blog and postgres.fm for new community findings

### Adding new rules:

Every rule MUST have:
- A direct PG documentation URL, OR
- An explicit "community heuristic" label with:
  - A URL to the specific publication
  - Organization or publication
  - Specific blog post title, conference talk, or URL
- No rule may cite "common knowledge" or "best practice" without a named source

### Sources registry (maintain this list):

| Source | Person | Affiliation | Topics |
|--------|--------|-------------|--------|
| postgresql.org/docs | PostgreSQL Global Development Group | Official | All parameters, behavior |
| enterprisedb.com/blog | enterprisedb.com/blog/autovacuum-tuning-basics | EDB (formerly 2ndQuadrant) | Cost formulas, tuning basics |
| thebuild.com/blog | thebuild.com blog | PGExperts | cost_limit, naptime, general tuning |
| citusdata.com/blog | citusdata.com autovacuum blog post | Citus/Microsoft | Workers, memory, large tables |
| cybertec-postgresql.com | cybertec-postgresql.com blog | Cybertec | Monitoring queries, blockers |
| ardentperf.com | [Zero autovacuum_vacuum_cost_delay, Write Storms, and You](https://ardentperf.com/2026/04/12/zero-autovacuum_cost_delay-write-storms-and-you/) | - | cost_delay=0 write storms |
| pganalyze.com/blog | pganalyze blog | pganalyze | Scale factors, monitoring |
| postgres.fm | postgres.fm hosts | postgres.ai, pgMustard | 4-pillar framework, 1% rule, memory |
| learn.microsoft.com | Microsoft | Azure PG team | Cost sharing, per-table exemption |
| percona.com/blog | percona.com blog | Percona | Threshold tuning, logging |

---

## PART 10 - COMPLETE RULE INDEX

| ID | Title | Pillar | Severity | Scope | PG Range |
|----|-------|--------|----------|-------|----------|
| G01 | Autovacuum Disabled | SAFETY | CRITICAL | GLOBAL | all |
| G02 | Workers Low for Workload | WORKERS | WARNING | GLOBAL | all |
| G03 | Workers High Without Cost Limit | WORKERS/THROTTLING | WARNING | GLOBAL | all |
| G04 | Naptime High Many Databases | FREQUENCY | WARNING | GLOBAL | all |
| G05 | Naptime Default High Churn | FREQUENCY | INFO | GLOBAL | all |
| G06 | Insert Vacuum Not Applicable | FREQUENCY | INFO | GLOBAL | <13 |
| G07 | Insert Threshold Large Tables | FREQUENCY | WARNING | GLOBAL | 13+ |
| G08 | Max Threshold Missing | FREQUENCY | INFO | GLOBAL | <18 |
| G09 | Cost Delay High Old Default | THROTTLING | WARNING | GLOBAL | <12 |
| G10 | Cost Delay Zero Risk | THROTTLING | WARNING | GLOBAL | all |
| G11 | Cost Limit Default Low | THROTTLING | WARNING | GLOBAL | all |
| G12 | Cost Page Miss Old Default | THROTTLING | INFO | GLOBAL | <14 |
| G13 | Effective Throughput Low | THROTTLING | WARNING | GLOBAL | all |
| G14 | Work Mem Inherited Risky (PG17+) | MEMORY | WARNING | GLOBAL | 17+ |
| G15 | Work Mem Inherited Unclear | MEMORY | INFO | GLOBAL | <17 |
| G16 | Failsafe Not Available | SAFETY | INFO | GLOBAL | <14 |
| G17 | Track Counts Disabled | SAFETY | CRITICAL | GLOBAL | all |
| G18 | Buffer Usage Limit Low | THROTTLING | INFO | GLOBAL | 16+ |
| B01 | xmin Horizon Long Transaction | BLOCKERS | CRITICAL | GLOBAL | all |
| B02 | xmin Horizon Idle in Transaction | BLOCKERS | CRITICAL | GLOBAL | all |
| B03 | xmin Horizon Orphaned Prepared Txn | BLOCKERS | CRITICAL | GLOBAL | all |
| B04 | xmin Horizon Stale Replication Slot | BLOCKERS | CRITICAL | GLOBAL | all |
| T01 | Vacuum Scale Factor High | FREQUENCY | WARNING | TABLE | all |
| T02 | Analyze Scale Factor High | FREQUENCY | WARNING | TABLE | all |
| T03 | Insert Scale Factor High | FREQUENCY | WARNING | TABLE | 13+ |
| T04 | Wraparound Danger | SAFETY | CRITICAL | TABLE | all |
| T05 | Wraparound Emergency | SAFETY | CRITICAL | TABLE | all |
| T06 | High Dead Tuple Ratio | FREQUENCY | CRITICAL | TABLE | all |
| T07 | Never Vacuumed | FREQUENCY | WARNING | TABLE | all |
| T08 | Stale Vacuum | FREQUENCY | WARNING | TABLE | all |
| T09 | Stale Analyze | FREQUENCY | WARNING | TABLE | all |
| T10 | Insert Heavy Never Vacuumed | FREQUENCY | WARNING | TABLE | 13+ |
| T11 | Per-Table Autovacuum Disabled | SAFETY | WARNING | TABLE | all |
| T12 | Per-Table Cost Limit Exempt | THROTTLING | INFO | TABLE | all |
| T13 | Bloat Estimate Unreliable | FREQUENCY | INFO | TABLE | all |
| T14 | Long-Running Vacuum | THROTTLING | INFO | TABLE | all |

**Total: 18 global rules + 4 blocker rules + 14 table rules = 36 rules**

---

## PART 11 - IMPLEMENTATION ARCHITECTURE (Python)

### Decision: Python with psycopg3

**Rationale**: Fastest to build and iterate on rules. psycopg3 is pure Python
(no libpq C dependency), works on any machine with Python 3.10+. Rules are
just dicts + lambdas - adding/modifying a rule is ~10 lines.

### Project Structure

```
pg-autovacuum-advisor/
├-- pyproject.toml                 # Package metadata, deps, entry point
├-- README.md                      # Usage, installation, rule catalogue
├-- CONTRIBUTING.md                # How to add rules, version maintenance
├-- SPEC.md                        # This document
├-- src/
│   └-- pg_autovacuum_advisor/
│       ├-- __init__.py            # Version string
│       ├-- __main__.py            # Entry point (python -m pg_autovacuum_advisor)
│       ├-- cli.py                 # argparse CLI definition
│       ├-- collector.py           # SQL queries, data collection
│       ├-- metrics.py             # Derived metric calculations (M01-M11)
│       ├-- rules/
│       │   ├-- __init__.py        # Rule registry, evaluation engine
│       │   ├-- models.py          # Rule dataclass, Finding dataclass
│       │   ├-- workers.py         # G02, G03
│       │   ├-- frequency.py       # G04-G08, T01-T03, T06-T10
│       │   ├-- throttling.py      # G09-G13, G18, T12, T14
│       │   ├-- memory.py          # G14, G15
│       │   ├-- blockers.py        # B01-B04
│       │   └-- safety.py          # G01, G16, G17, T04, T05, T11, T13
│       ├-- context.py             # Context object (all collected + derived data)
│       ├-- platform.py            # RDS/Aurora/self-hosted detection
│       ├-- formatters/
│       │   ├-- __init__.py
│       │   ├-- text.py            # Terminal report formatter
│       │   ├-- json_out.py        # JSON output formatter
│       │   └-- sql_fixes.py       # fixes.sql generator
│       └-- version_compat.py      # Version-gated query selection
├-- tests/
│   ├-- conftest.py                # Shared fixtures (mock contexts)
│   ├-- test_collector.py          # Query generation tests
│   ├-- test_metrics.py            # Derived metric math tests
│   ├-- test_rules/
│   │   ├-- test_workers.py
│   │   ├-- test_frequency.py
│   │   ├-- test_throttling.py
│   │   ├-- test_memory.py
│   │   ├-- test_blockers.py
│   │   └-- test_safety.py
│   ├-- test_formatters.py         # Output formatting tests
│   ├-- test_platform.py           # RDS detection tests
│   └-- fixtures/                  # Synthetic data for each PG version
│       ├-- pg12_defaults.json
│       ├-- pg14_defaults.json
│       ├-- pg16_defaults.json
│       ├-- pg17_high_churn.json
│       └-- pg18_defaults.json
└-- scripts/
    └-- run_against_docker.sh      # Test against real PG (docker-compose)
```

### Dependencies (minimal)

```toml
[project]
name = "pg-autovacuum-advisor"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = [
    "psycopg[binary]>=3.1",   # PG driver (pure Python + optional C speedup)
]

[project.optional-dependencies]
dev = [
    "pytest>=7.0",
    "pytest-cov",
    "ruff",                    # Linting
]

[project.scripts]
pg-av-advisor = "pg_autovacuum_advisor.cli:main"
```

### Core Data Model

```python
@dataclass
class Rule:
    id: str                          # "G11", "T01"
    title: str                       # "Cost Limit Default Low"
    pillar: str                      # WORKERS|FREQUENCY|THROTTLING|MEMORY|BLOCKERS|SAFETY
    severity: str                    # CRITICAL|WARNING|INFO
    applies_to: str                  # GLOBAL|TABLE
    pg_min: int                      # 0 = no lower bound
    pg_max: int                      # 0 = no upper bound
    condition: Callable[[Context], bool]
    message: Callable[[Context], str]
    fix: Callable[[Context], str | None]   # None = no automated fix
    source: str
    caveats: str | None = None

@dataclass
class Finding:
    rule: Rule
    context: dict                     # Interpolation values used in message
    table: tuple[str, str] | None     # (schema, name) if table-level
    message: str                      # Rendered message
    fix_sql: str | None               # Rendered fix
    platform_note: str | None         # RDS/Aurora-specific guidance

@dataclass
class Context:
    # Raw collected data
    version_num: int
    gucs: dict[str, GucValue]
    tables: list[TableStats]
    overrides: dict[tuple[str, str], dict[str, str]]
    sizes: dict[tuple[str, str], TableSize]
    running_vacuums: list[dict]
    wraparound: list[dict]
    database_count: int
    xmin_blockers: list[dict]
    prepared_txns: list[dict]
    replication_slots: list[dict]
    partitioned_tables: dict[str, int]
    
    # Derived metrics
    effective_cost_limit: int
    effective_cost_delay_ms: float
    per_worker_budget: float
    read_throughput_mb_s: float
    write_throughput_mb_s: float
    effective_work_mem_mb: int
    max_av_memory_mb: int
    xmin_horizon_age: int | None
    total_table_bytes: int
    table_count: int
    
    # Platform
    platform: str                     # "self-hosted" | "rds" | "aurora"
```

### RDS/Aurora Detection & Fix Adaptation

```python
def detect_platform(conn) -> str:
    """Detect if connected to RDS, Aurora, or self-hosted."""
    # Check for RDS-specific roles
    cur = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='rds_superuser')"
    )
    is_rds = cur.fetchone()[0]
    
    if not is_rds:
        return "self-hosted"
    
    # Distinguish Aurora from RDS
    cur = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM pg_settings WHERE name='rds.logical_replication')"
    )
    # Aurora has aurora-specific settings
    cur = conn.execute(
        "SHOW server_version"  # Aurora includes 'Aurora' in some contexts
    )
    # Additional heuristic: aurora_version() function
    try:
        conn.execute("SELECT aurora_version()")
        return "aurora"
    except:
        return "rds"
```

Fix output adapts per platform:

```python
def format_fix(rule_id: str, fix_sql: str, platform: str) -> str:
    if platform == "self-hosted":
        return fix_sql
    elif platform in ("rds", "aurora"):
        # ALTER SYSTEM doesn't work on RDS
        if "ALTER SYSTEM" in fix_sql:
            param = extract_param_from_alter_system(fix_sql)
            value = extract_value_from_alter_system(fix_sql)
            return (
                f"-- RDS/Aurora: ALTER SYSTEM is not available.\n"
                f"-- Set in Parameter Group:\n"
                f"--   Parameter: {param}\n"
                f"--   Value:     {value}\n"
                f"-- Apply: dynamic parameters take effect immediately.\n"
                f"-- Static parameters (e.g., max_workers) require reboot."
            )
        else:
            # Per-table ALTER TABLE works on RDS
            return fix_sql
```

### Installation & Usage

```bash
# Install from GitHub (not yet on PyPI)
pip install "git+https://github.com/dwarkarao/pg_autovacuum_advisor.git"

# Or install from source
pip install -e .

# Run
pg-av-advisor -H mydb.cluster-xyz.us-east-1.rds.amazonaws.com \
              -d mydb -U monitor_user

# With connection string
pg-av-advisor --connection-string "postgresql://user:pass@host:5432/db?sslmode=require"

# JSON output for CI/CD
pg-av-advisor -H localhost -d mydb --json --json-file report.json

# Only check throttling and memory
pg-av-advisor -H localhost -d mydb --pillar throttling --pillar memory

# Skip specific rules
pg-av-advisor -H localhost -d mydb --skip-rule T13 --skip-rule G06
```

### Testing Strategy

```
tests/
├-- Unit tests (no PG needed):
│   - Rule conditions against synthetic Context objects
│   - Metric calculations with known inputs/outputs
│   - Output formatting
│   - Version gating logic
│
├-- Integration tests (docker PG):
│   - Real queries against PG 14-19 (CI: tests/integration, GitHub Actions)
│   - Verify collector handles version differences
│   - End-to-end: connect → collect → evaluate → report
│
└-- Fixtures (JSON snapshots):
    - Known-bad configs for each rule
    - Edge cases (empty DB, 1000-table DB, wraparound-near)
```

### Resolved Design Decisions

| Decision | Resolution |
|----------|-----------|
| D1: Delivery | Python CLI, pip-installable |
| D2: Scope | Single database, cluster-level queries from same connection |
| D3: Fixes | Generate for tables that violate rules; --comprehensive for top-N |
| D4: Thresholds | Hardcoded with sensible defaults (opinionated tool) |
| D5: Mode | Run once, produce report, exit. No interactive/watch mode in v1 |
| D6: Platform | Auto-detect RDS/Aurora, adapt fix output accordingly |
