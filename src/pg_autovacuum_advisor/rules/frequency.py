from __future__ import annotations

from ..sqlutil import qualified
from .models import Rule

FREQUENCY_RULES: list[Rule] = [
    Rule(
        id="G04",
        title="Naptime High - Many Databases",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_int("autovacuum_naptime", 60) >= 60 and ctx.database_count > 10
        ),
        message=lambda ctx: (
            f"With {ctx.database_count} databases, autovacuum naptime of "
            f"{ctx.guc_int('autovacuum_naptime', 60)}s means each database gets examined "
            f"roughly every {ctx.guc_int('autovacuum_naptime', 60) * ctx.database_count // ctx.guc_int('autovacuum_max_workers', 3)}s. "
            "Consider lowering to 10-15s."
        ),
        fix=lambda ctx: "ALTER SYSTEM SET autovacuum_naptime = '10s';\nSELECT pg_reload_conf();",
        source=(
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-NAPTIME "
            "(the launcher visits one database per naptime interval)"
        ),
    ),
    Rule(
        id="G05",
        title="Naptime Default - High Churn Detected",
        pillar="FREQUENCY",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_int("autovacuum_naptime", 60) >= 60
            and sum(1 for t in ctx.tables if t.n_dead_tup > 50000) > 0
        ),
        message=lambda ctx: (
            f"autovacuum_naptime={ctx.guc_int('autovacuum_naptime', 60)}s (default 60s). "
            f"{sum(1 for t in ctx.tables if t.n_dead_tup > 50000)} tables have >50k dead tuples. "
            "Faster eligibility checks may help. Consider 10-15s for OLTP workloads."
        ),
        fix=lambda ctx: "ALTER SYSTEM SET autovacuum_naptime = '15s';\nSELECT pg_reload_conf();",
        source=(
            "community heuristic - https://postgres.fm/episodes/autovacuum "
            "(recommends naptime of a few seconds for high-churn OLTP); "
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-NAPTIME"
        ),
        caveats=(
            "Aggressive naptime without resolving xmin horizon blockers can cause "
            "logging storms if log_autovacuum_min_duration=0"
        ),
    ),
    Rule(
        id="G06",
        title="Insert Vacuum Not Applicable",
        pillar="FREQUENCY",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=129999,
        condition=lambda ctx: True,
        message=lambda ctx: (
            f"Running PG {ctx.version_string}. autovacuum_vacuum_insert_threshold was added "
            "in PG13. Insert-only tables will NOT be auto-vacuumed for visibility map / "
            "freezing benefits. Index-only scan performance may degrade on insert-heavy tables."
        ),
        fix=lambda ctx: None,
        source="https://www.postgresql.org/docs/13/release-13.html",
    ),
    Rule(
        id="G07",
        title="Insert Threshold - Large Insert Tables",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=130000,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_float("autovacuum_vacuum_insert_scale_factor", 0.2) >= 0.1
            and any(
                t.n_ins_since_vacuum is not None and t.n_ins_since_vacuum > 500000
                for t in ctx.tables
            )
        ),
        message=lambda ctx: (
            f"autovacuum_vacuum_insert_scale_factor="
            f"{ctx.guc_float('autovacuum_vacuum_insert_scale_factor', 0.2)} (default 0.2). "
            f"{sum(1 for t in ctx.tables if t.n_ins_since_vacuum and t.n_ins_since_vacuum > 500000)} "
            "insert-heavy tables are accumulating large insert counts before vacuum maintains "
            "their visibility maps. Consider 0.01-0.05."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET autovacuum_vacuum_insert_scale_factor = 0.01;\n"
            "SELECT pg_reload_conf();"
        ),
        source=(
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-VACUUM-INSERT-SCALE-FACTOR; "
            "community heuristic - https://postgres.fm/episodes/autovacuum (1% scale factors for OLTP)"
        ),
    ),
    Rule(
        id="G08",
        title="Max Threshold Missing",
        pillar="FREQUENCY",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=179999,
        condition=lambda ctx: any(
            _table_threshold_high(ctx, t) for t in ctx.tables
        ),
        message=lambda ctx: (
            f"autovacuum_vacuum_max_threshold (PG18+) is not available on PG {ctx.version_string}. "
            f"{sum(1 for t in ctx.tables if _table_threshold_high(ctx, t))} tables won't trigger "
            "vacuum until >1M dead tuples accumulate. Mitigate with per-table "
            "autovacuum_vacuum_scale_factor overrides."
        ),
        fix=lambda ctx: None,
        source="https://www.postgresql.org/docs/18/runtime-config-autovacuum.html",
    ),
    # --- TABLE-LEVEL FREQUENCY RULES ---
    Rule(
        id="T01",
        title="Vacuum Scale Factor High - Large Table",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: (
            ctx.effective_table_scale_factor(t.schema, t.name) >= 0.1
            and _reltuples(ctx, t) > 1_000_000
        ),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name} has {_reltuples(ctx, t):,} rows with "
            f"autovacuum_vacuum_scale_factor="
            f"{ctx.effective_table_scale_factor(t.schema, t.name)}. "
            f"Vacuum won't trigger until ~{int(ctx.effective_table_scale_factor(t.schema, t.name) * _reltuples(ctx, t)):,} "
            "dead tuples accumulate. For tables >1M rows, 0.01-0.02 is recommended."
        ),
        fix=lambda ctx, t: (
            f"ALTER TABLE {qualified(t.schema, t.name)} SET (autovacuum_vacuum_scale_factor = 0.01);"
        ),
        source=(
            "community heuristic - https://www.enterprisedb.com/blog/autovacuum-tuning-basics "
            "(0.01 scale factor for large tables); "
            "https://www.citusdata.com/blog/2016/11/04/autovacuum-not-the-enemy/; "
            "https://postgres.fm/episodes/autovacuum"
        ),
        caveats="community heuristic - validate against your write rate.",
    ),
    Rule(
        id="T02",
        title="Analyze Scale Factor High - Large Table",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: (
            ctx.effective_analyze_scale_factor(t.schema, t.name) >= 0.05
            and _reltuples(ctx, t) > 1_000_000
        ),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name} has {_reltuples(ctx, t):,} rows with "
            f"autovacuum_analyze_scale_factor="
            f"{ctx.effective_analyze_scale_factor(t.schema, t.name)}. "
            f"Statistics won't refresh until ~{int(ctx.effective_analyze_scale_factor(t.schema, t.name) * _reltuples(ctx, t)):,} "
            "modifications accumulate. Stale stats cause bad query plans. Consider 0.01."
        ),
        fix=lambda ctx, t: (
            f"ALTER TABLE {qualified(t.schema, t.name)} SET (autovacuum_analyze_scale_factor = 0.01);"
        ),
        source=(
            "community heuristic - https://postgres.fm/episodes/autovacuum (1% scale factors); "
            "https://pganalyze.com/blog/visualizing-and-tuning-postgres-autovacuum; "
            "https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-STATISTICS"
        ),
    ),
    Rule(
        id="T03",
        title="Insert Scale Factor High - Large Table",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=130000,
        pg_max=0,
        condition=lambda ctx, t: (
            ctx.effective_insert_scale_factor(t.schema, t.name) >= 0.1
            and _reltuples(ctx, t) > 1_000_000
            and t.n_ins_since_vacuum is not None
            and t.n_ins_since_vacuum > 100000
        ),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name} has {_reltuples(ctx, t):,} rows, "
            f"{t.n_ins_since_vacuum:,} inserts since last vacuum, and "
            f"insert_scale_factor={ctx.effective_insert_scale_factor(t.schema, t.name)}. "
            "Visibility map is not being maintained frequently enough. "
            "Index-only scans degrade. Consider 0.01."
        ),
        fix=lambda ctx, t: (
            f"ALTER TABLE {qualified(t.schema, t.name)} SET (autovacuum_vacuum_insert_scale_factor = 0.01);"
        ),
        source=(
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-VACUUM-INSERT-SCALE-FACTOR; "
            "community heuristic - https://postgres.fm/episodes/autovacuum"
        ),
    ),
    Rule(
        id="T06",
        title="High Dead Tuple Ratio",
        pillar="FREQUENCY",
        severity="CRITICAL",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: (
            t.n_dead_tup > 10000
            and (t.n_live_tup + t.n_dead_tup) > 0
            and (t.n_dead_tup / (t.n_live_tup + t.n_dead_tup)) > 0.2
        ),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name}: "
            f"{t.n_dead_tup / (t.n_live_tup + t.n_dead_tup) * 100:.0f}% dead tuples "
            f"({t.n_dead_tup:,} dead / {t.n_live_tup:,} live). "
            "This bloats the table, pollutes shared_buffers and page cache, "
            "increases WAL volume, and degrades query performance."
        ),
        fix=lambda ctx, t: f"VACUUM ANALYZE {qualified(t.schema, t.name)};",
        source="https://www.postgresql.org/docs/current/monitoring-stats.html",
    ),
    Rule(
        id="T07",
        title="Never Vacuumed",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: (
            t.last_autovacuum is None
            and t.autovacuum_count == 0
            and t.last_vacuum is None
            and t.vacuum_count == 0
            and _reltuples(ctx, t) > 10000
            and not ctx.table_has_autovacuum_disabled(t.schema, t.name)
        ),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name} ({_reltuples(ctx, t):,} rows) has never been "
            "vacuumed, automatically or manually. Autovacuum may be skipping it (cost "
            "exhaustion, threshold never reached, or workers always occupied)."
        ),
        fix=lambda ctx, t: f"VACUUM ANALYZE {qualified(t.schema, t.name)};",
        source="https://www.postgresql.org/docs/current/monitoring-stats.html",
        caveats=(
            "Tables maintained by scheduled manual VACUUM do not fire this rule; "
            "tables with autovacuum disabled per-table are reported by T11 instead."
        ),
    ),
    Rule(
        id="T08",
        title="Stale Vacuum",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _stale_vacuum(ctx, t),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name}: last auto-vacuumed {t.last_autovacuum}. "
            f"Currently has {t.n_dead_tup:,} dead tuples. Autovacuum may not be keeping up."
        ),
        fix=lambda ctx, t: f"VACUUM ANALYZE {qualified(t.schema, t.name)};",
        source="community heuristic",
    ),
    Rule(
        id="T09",
        title="Stale Analyze",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _stale_analyze(ctx, t),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name}: {t.n_mod_since_analyze:,} modifications since last "
            f"analyze ({t.n_mod_since_analyze / max(_reltuples(ctx, t), 1) * 100:.0f}% of rows). "
            "Query planner statistics are stale, which may cause bad execution plans."
        ),
        fix=lambda ctx, t: f"ANALYZE {qualified(t.schema, t.name)};",
        source="https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-STATISTICS",
    ),
    Rule(
        id="T10",
        title="Insert-Heavy Table Never Vacuumed",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=130000,
        pg_max=0,
        condition=lambda ctx, t: (
            t.n_ins_since_vacuum is not None
            and t.n_ins_since_vacuum > 100000
            and t.last_autovacuum is None
            and t.last_vacuum is None
            and _reltuples(ctx, t) > 50000
            and not ctx.table_has_autovacuum_disabled(t.schema, t.name)
        ),
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name}: {t.n_ins_since_vacuum:,} inserts since last vacuum, "
            "but never auto-vacuumed. The visibility map is stale - index-only scans will do "
            "unnecessary heap fetches. Insert threshold may be too high."
        ),
        fix=lambda ctx, t: f"VACUUM ANALYZE {qualified(t.schema, t.name)};",
        source=(
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-VACUUM-INSERT-THRESHOLD; "
            "https://www.postgresql.org/docs/current/storage-vm.html (visibility map and "
            "index-only scans)"
        ),
    ),
    Rule(
        id="T15",
        title="Visibility Map Stale - Large Table",
        pillar="FREQUENCY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _vm_stale(ctx, t),
        message=lambda ctx, t: _vm_stale_msg(ctx, t),
        fix=lambda ctx, t: f"VACUUM {qualified(t.schema, t.name)};",
        source=(
            "https://www.postgresql.org/docs/current/storage-vm.html (only vacuum sets "
            "all-visible bits); "
            "https://www.postgresql.org/docs/current/indexes-index-only-scans.html "
            "(index-only scans need the visibility map to skip heap fetches)"
        ),
        caveats=(
            "A low all-visible fraction is expected on write-hot tables; it matters most "
            "for tables that serve index-only scans. Lower the table's scale factors if "
            "this recurs after a manual VACUUM."
        ),
    ),
]


def _reltuples(ctx, t) -> int:
    size = ctx.sizes.get((t.schema, t.name))
    if size and size.reltuples > 0:
        return size.reltuples
    return max(t.n_live_tup + t.n_dead_tup, 0)


def _table_threshold_high(ctx, t) -> bool:
    size = ctx.sizes.get((t.schema, t.name))
    if size is None:
        return False
    sf = ctx.effective_table_scale_factor(t.schema, t.name)
    threshold = ctx.guc_int("autovacuum_vacuum_threshold", 50) + sf * size.reltuples
    return threshold > 1_000_000


def _stale_vacuum(ctx, t) -> bool:
    if t.last_autovacuum is None:
        return False
    if t.n_dead_tup <= 1000:
        return False
    if _reltuples(ctx, t) <= 10000:
        return False
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    if hasattr(t.last_autovacuum, "tzinfo") and t.last_autovacuum.tzinfo is None:
        last = t.last_autovacuum.replace(tzinfo=timezone.utc)
    else:
        last = t.last_autovacuum
    return (now - last) > timedelta(days=7)


def _stale_analyze(ctx, t) -> bool:
    reltuples = _reltuples(ctx, t)
    if reltuples == 0:
        return False
    if t.n_mod_since_analyze <= 10000:
        return False
    mod_ratio = t.n_mod_since_analyze / reltuples
    if mod_ratio <= 0.1:
        return False
    if t.last_autoanalyze is None:
        return True
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    if hasattr(t.last_autoanalyze, "tzinfo") and t.last_autoanalyze.tzinfo is None:
        last = t.last_autoanalyze.replace(tzinfo=timezone.utc)
    else:
        last = t.last_autoanalyze
    return (now - last) > timedelta(days=1)


def _vm_stale(ctx, t) -> bool:
    size = ctx.sizes.get((t.schema, t.name))
    if size is None:
        return False
    frac = size.visibility_fraction
    if frac is None:
        return False
    # Only meaningful on tables big enough that heap fetches hurt,
    # and only when the table has actually been vacuumed before
    # (never-vacuumed tables are covered by T07/T10).
    return (
        size.relpages > 10000          # > ~80 MB
        and frac < 0.5
        and (t.last_autovacuum is not None or t.last_vacuum is not None)
    )


def _vm_stale_msg(ctx, t) -> str:
    size = ctx.sizes.get((t.schema, t.name))
    frac = size.visibility_fraction if size else 0
    return (
        f"Table {t.schema}.{t.name}: only {frac * 100:.0f}% of its "
        f"{size.relpages:,} pages are marked all-visible in the visibility map. "
        "Index-only scans on this table must fetch heap pages for the rest, "
        "degrading toward regular index scans. Vacuum is not running often "
        "enough to keep the visibility map fresh."
    )
