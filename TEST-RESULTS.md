# Live Test Campaign Results

## Campaign 2: 2026-12-09 (v0.2.0, 12 targets, PG14-19)

Targets (eu-north-1, all private, reached through an SSM-managed runner):

| Target | Versions | Notes |
|--------|----------|-------|
| RDS PostgreSQL `db.t4g.micro` | 14.25, 15.20, 16.16, 17.12, 18.7 | default parameter groups |
| Aurora PostgreSQL Serverless v2 | 18.6 | default cluster parameter group |
| Self-hosted (PGDG packages, Ubuntu 24.04) | 14.25, 15.20, 16.16, 17.12, 18.7, 19.0 | stock defaults + `max_prepared_transactions=10` |

Scenario per target (`scripts/table_zoo.sql` + `scripts/zoo_extra.sql`):

1. Load the table zoo plus `zoo."Mixed Case"` (mixed case + space, autovacuum off, 50% dead).
2. Hold an idle-in-transaction session with an assigned XID (and a prepared
   transaction where `max_prepared_transactions > 0`).
3. Run the advisor as a dedicated `pg_monitor` role (the recommended production setup).
4. Run it as a role **without** `pg_monitor`.
5. Verify the advisor's session refuses writes and reports its `application_name`.
6. Apply the generated `fixes.sql` with `psql -v ON_ERROR_STOP=1`, `ANALYZE`, run again.

### Results

| Check | Result |
|-------|--------|
| Platform detection | 12/12 correct (5 `rds`, 1 `aurora`, 6 `self-hosted`) |
| Rule evaluation errors | 0 on every target, including PG19 |
| Applicable rules | 32 (PG14-15), 33 (PG16, 18, 19), 34 (PG17) |
| `pg_monitor` run | complete on all targets except where stats were reset < 24h ago (correctly flagged) |
| No-`pg_monitor` run | 12/12 flagged `data_quality.complete=false` with the GRANT hint; no crash |
| Read-only session | 12/12 rejected a write with `ReadOnlySqlTransaction` |
| Mixed-case identifier | 12/12 emitted `zoo."Mixed Case"` correctly quoted |
| `fixes.sql` applied | 12/12 applied with zero errors (RDS/Aurora: `ALTER TABLE`/`VACUUM` only; Parameter Group guidance in comments) |
| After fixes | 12/12 exit 0: every CRITICAL/WARNING cleared; only INFO (`T12`, `G15`) remains |
| `tests/integration` suite | 4/4 on self-hosted 14-19, RDS 14, RDS 18, Aurora 18 |

Findings on load (first run), consistent across versions:

- `heavy_bloat` and `Mixed Case`: T06 (critical) + T11 + T13; T07/T10 correctly suppressed (D2 holds).
- `hot_dml`, `insert_only`: T01 + T02 with default scale factors.
- `queue_pattern`: T12. `cold_archive`, `tiny_lookup`, `light_bloat`: no findings (D1 holds).
- Self-hosted only: G05/G07 (stock `autovacuum_naptime=60s`); RDS/Aurora ship 15s.

### Defects found and fixed in this campaign

- **D4. Unquoted identifiers in fixes.sql.** `VACUUM zoo.Mixed Case` would not
  parse, and `ALTER TABLE public.Orders` targets `orders`, not `"Orders"`. Fixes
  now use `quote_ident()` semantics; validated by applying fixes on all 12 targets.
- **D5. T14 substring match.** A vacuum on `tuned_hot_dml` was attributed to
  `hot_dml` too, and `pg_stat_progress_vacuum` rows from other databases were
  considered. Now matched on exact schema + table within the current database.
- **D6. Usage errors exited 2** (argparse default), indistinguishable from
  "critical findings" in CI. All "could not run" cases now exit 3.
- **D7. Silent rule failures.** Exceptions in a rule were swallowed and the rule
  looked "passed". They are now reported (DATA QUALITY / `data_quality.rule_errors`).
- **D8. T05 overstated urgency** ("WILL enter read-only mode" at 180M XIDs).

### Version and platform discoveries

- **V5. PG19 adds autovacuum prioritisation and parallelism settings:**
  `autovacuum_{vacuum,vacuum_insert,analyze,freeze,multixact_freeze}_score_weight`
  and `autovacuum_max_parallel_workers`. The advisor runs cleanly on PG19 but has
  no rules for these yet (candidate follow-up).
- **V6. PG18 settings confirmed live:** `autovacuum_vacuum_max_threshold`,
  `autovacuum_worker_slots`, `vacuum_max_eager_freeze_failure_rate`, `vacuum_truncate`.
- **V7. Timing artifact, not a defect:** on self-hosted (naptime 60s),
  `tuned_hot_dml` showed T07/T10 ("never vacuumed") on the first run right after
  load because autovacuum had not reached it yet; RDS (naptime 15s) had already
  vacuumed it.
- **V8. Account-level VPC Block Public Access** (`block-ingress`) prevents
  instances with public IPs from reaching the internet *or* SSM via the IGW.
  A runner must sit behind a NAT gateway (or use VPC endpoints).

---

## Campaign 1: 2026-07-31

Test date: 2026-07-31 (updated from live RDS runs)
Instances: RDS `db.t4g.micro`, PostgreSQL 13.23 and 17.10, eu-north-1
Method: identical "table zoo" workload (scripts/table_zoo.sql) loaded into both
versions; advisor run with (a) RDS default parameter group, (b) a tuned group
(cost_limit=1000, scale factors=0.02, naptime=15s). Per-table statistics
captured from pg_stat_user_tables and pg_class after each phase.

## Test matrix

| Phase | PG13 findings | PG17 findings |
|-------|---------------|---------------|
| Defaults | G15, G16, T01 x2, T02 x2, T06, T07 x2, T10, T11, T12, T13 x9 | same minus G15, G16 |
| Tuned | G15, G16, T06, T07 x2, T10, T11, T12, T13 x9 | same minus G15, G16 |

Exit code 2 (critical present) in all four runs, driven by T06 on zoo.heavy_bloat.

## What worked correctly

1. **Effective-value resolution.** zoo.tuned_hot_dml (per-table scale factors
   0.01) never fired T01/T02 while its identical-churn twin zoo.hot_dml did.
   The per-table override path is validated end to end.
2. **Tuned-settings response.** After the parameter group change
   (sf 0.1 -> 0.02), T01/T02 correctly stopped firing on hot_dml and
   insert_only. The advisor tracks live GUC changes with no caching artifacts.
3. **Version gating.** G16 (failsafe missing) fired only on PG13.
   Derived metrics updated correctly when cost_limit changed
   (156 MB/s -> 781 MB/s with RDS's cost_page_miss=5).
4. **Autovacuum behavior between phases** (observed, not advisor):
   with tuned settings both versions cleaned all zoo churn within minutes -
   every vacuumed table reached 100% all-visible pages. The advisor's "raise
   cost_limit, lower scale factors" advice demonstrably produces this outcome.
5. **tiny_lookup (50 rows)** never triggered any threshold-based rule.
6. **Partitioned tables**: each partition tracked independently; churn
   concentrated in parted_r1 was vacuumed per-partition.

## Defects found (fixed in this commit)

### D1. T07 false positive on manually vacuumed tables
zoo.cold_archive was bulk-loaded then manually VACUUM ANALYZEd (vacuum_count=1,
last_vacuum set). T07 ("never vacuumed") still fired on both versions because
the condition only checked last_autovacuum/autovacuum_count. A table kept
healthy by scheduled manual vacuum is not a problem table.
**Fix:** T07 now requires no vacuum of ANY kind (auto or manual).

### D2. Redundant findings when autovacuum is disabled per-table
zoo.heavy_bloat (autovacuum_enabled=false) produced four findings: T06 (dead
ratio), T07 (never vacuumed), T10 (insert-heavy never vacuumed), T11 (disabled).
T07 and T10 are symptoms of the T11 root cause; reporting them separately
suggests three problems where there is one decision to review.
**Fix:** T07 and T10 are suppressed when the table has autovacuum_enabled=false
(T11 + T06 carry the finding).

### D3. T13 noise: fired on 9 of 11 zoo tables including a 50-row lookup
Nearly every real table has a text/jsonb column, so "bloat estimate
unreliable" fired almost everywhere, including zoo.tiny_lookup (50 rows).
As specified, T13's purpose is to qualify bloat numbers BEFORE they are
trusted - not to annotate every table with a text column.
**Fix:** T13 now fires only when the table also shows a bloat signal
(dead ratio > 10% with > 5,000 dead tuples), i.e., exactly when someone
would be tempted to measure bloat.

## Version and platform discoveries (documented, no code change)

### V1. RDS PG17 sets autovacuum_work_mem explicitly; PG13 leaves -1
G15 (work_mem inheritance coupling) fired on PG13 but not PG17 - not because
of a version-gated rule, but because RDS's PG17 default parameter group sets
autovacuum_work_mem=64MB explicitly while PG13's leaves it at -1. Consistent
with the PG17 removal of the silent 1GB vacuum memory cap: the platform
defends itself against unbounded inheritance. The advisor read both correctly.

### V2. PG17 lists partitioned parent tables in pg_stat_user_tables
The zoo.parted parent (relpages=0, no storage) appears in PG17's
pg_stat_user_tables but not PG13's. No advisor rule misfired on the parent
row: size gates and the visibility_fraction None-guard held. Regression test
added to keep it that way.

### V3. RDS overrides stock PostgreSQL defaults on both versions
Confirmed on live instances: autovacuum_vacuum_scale_factor=0.1 (stock 0.2),
vacuum_cost_page_miss=5 (stock 10 on PG13, 2 on PG17), autovacuum_naptime=15s
(stock 60s). Any advisor that assumes stock defaults would be wrong on RDS in
both directions; reading pg_settings live is the only correct approach.

### V4. Parameter group switch requires reboot even for dynamic parameters
Attaching a DIFFERENT parameter group leaves ParameterApplyStatus=
pending-reboot; the values do not change until reboot, even though the same
parameters modified inside an already-attached group apply immediately. Tools
comparing "configured vs effective" values should read pg_settings, not the
RDS API.

## Rule outcome summary per zoo table (tuned phase, after fixes)

| Table | Design intent | Findings after fixes |
|-------|--------------|----------------------|
| heavy_bloat | 33% dead, av disabled | T06 (critical), T11, T13 |
| light_bloat | ~5% dead, healthy | none |
| hot_dml | large + churn, default sf | none once sf tuned (T01/T02 with default sf) |
| cold_archive | manual vacuum only | none (was: false T07) |
| insert_only | append-only | T01/T02 with default sf; none once tuned |
| md5_indexed | expression indexes | none (was: noisy T13) |
| queue_pattern | per-table cost override | T12 (info) |
| wide_jsonb | wide jsonb rows | none (was: noisy T13) |
| parted_r1..r4 | partition churn | none (vacuumed per partition) |
| tiny_lookup | 50 rows | none |
| tuned_hot_dml | pre-tuned per-table | none (validates override resolution) |
