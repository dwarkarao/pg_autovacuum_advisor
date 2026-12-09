from __future__ import annotations

from ..sqlutil import qualified, quote_literal
from .models import Rule

SAFETY_RULES: list[Rule] = [
    Rule(
        id="G01",
        title="Autovacuum Disabled",
        pillar="SAFETY",
        severity="CRITICAL",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: ctx.guc_str("autovacuum", "on") == "off",
        message=lambda ctx: (
            "Autovacuum is disabled globally. PostgreSQL will not automatically clean "
            "dead tuples. Bloat will grow unbounded and transaction ID wraparound is "
            "inevitable without manual VACUUM. Note: anti-wraparound vacuum still runs "
            "regardless, but regular cleanup does not."
        ),
        fix=lambda ctx: "ALTER SYSTEM SET autovacuum = on;\nSELECT pg_reload_conf();",
        source="https://www.postgresql.org/docs/current/runtime-config-autovacuum.html",
    ),
    Rule(
        id="G16",
        title="Failsafe Not Available",
        pillar="SAFETY",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=139999,
        condition=lambda ctx: True,
        message=lambda ctx: (
            f"Running PG {ctx.version_string}. vacuum_failsafe_age (PG14+) is not available. "
            "If anti-wraparound vacuum gets stuck behind a cost delay, there is no automatic "
            "bypass. Monitor XID age closely."
        ),
        fix=lambda ctx: None,
        source="https://www.postgresql.org/docs/14/runtime-config-resource.html",
    ),
    Rule(
        id="G17",
        title="Track Counts Disabled",
        pillar="SAFETY",
        severity="CRITICAL",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: ctx.guc_str("track_counts", "on") == "off",
        message=lambda ctx: (
            "track_counts is disabled. Autovacuum CANNOT determine which tables need "
            "vacuuming (it relies on pg_stat counters). Only anti-wraparound emergency "
            "vacuum will run."
        ),
        fix=lambda ctx: "ALTER SYSTEM SET track_counts = on;\nSELECT pg_reload_conf();",
        source="https://www.postgresql.org/docs/current/runtime-config-autovacuum.html",
    ),
    Rule(
        id="T04",
        title="Wraparound Danger",
        pillar="SAFETY",
        severity="CRITICAL",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _wraparound_danger(ctx, t),
        message=lambda ctx, t: _wraparound_danger_msg(ctx, t),
        fix=lambda ctx, t: f"VACUUM FREEZE {qualified(t.schema, t.name)};",
        source="https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-WRAPAROUND",
    ),
    Rule(
        id="T05",
        title="Wraparound Emergency",
        pillar="SAFETY",
        severity="CRITICAL",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _wraparound_emergency(ctx, t),
        message=lambda ctx, t: _wraparound_emergency_msg(ctx, t),
        fix=lambda ctx, t: f"VACUUM FREEZE {qualified(t.schema, t.name)};",
        source="https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-FOR-WRAPAROUND",
        caveats="Remove any xmin horizon blockers first.",
    ),
    Rule(
        id="T11",
        title="Per-Table Autovacuum Disabled",
        pillar="SAFETY",
        severity="WARNING",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: ctx.table_has_autovacuum_disabled(t.schema, t.name),
        message=lambda ctx, t: (
            f"Autovacuum is explicitly disabled for {t.schema}.{t.name} via storage parameters. "
            "Dead tuples and bloat accumulate unless manually managed. Only appropriate for "
            "queue tables with custom maintenance (e.g., PgQ, pgqueuer)."
        ),
        fix=lambda ctx, t: f"ALTER TABLE {qualified(t.schema, t.name)} RESET (autovacuum_enabled);",
        source="https://www.postgresql.org/docs/current/sql-createtable.html#SQL-CREATETABLE-STORAGE-PARAMETERS",
        caveats="Some queue implementations intentionally disable autovacuum. Verify before re-enabling.",
    ),
    Rule(
        id="T13",
        title="Bloat Estimate Unreliable",
        pillar="SAFETY",
        severity="INFO",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _bloat_unreliable(ctx, t),
        message=lambda ctx, t: _bloat_unreliable_msg(ctx, t),
        fix=lambda ctx, t: (
            f"SELECT * FROM pgstattuple({quote_literal(qualified(t.schema, t.name))}); "
            "-- requires pgstattuple extension"
        ),
        source="Known limitation of pg_catalog-based bloat estimation",
    ),
]


# PostgreSQL refuses to assign new XIDs when a database's age comes within
# ~3 million of 2^31 (1 million before PG14). Using the PG14+ margin keeps the
# estimate conservative for every supported version.
XID_STOP_LIMIT = 2**31 - 3_000_000
# Beyond the default vacuum_failsafe_age (1.6B) the situation is a genuine emergency.
XID_EMERGENCY_AGE = 1_600_000_000


def _get_wraparound_info(ctx, t):
    for w in ctx.wraparound:
        if w.schema == t.schema and w.name == t.name:
            return w
    return None


def _wraparound_danger(ctx, t) -> bool:
    w = _get_wraparound_info(ctx, t)
    if w is None:
        return False
    freeze_max = ctx.guc_int("autovacuum_freeze_max_age", 200000000)
    return w.xid_age > (freeze_max * 0.75) and w.xid_age <= (freeze_max * 0.9)


def _wraparound_danger_msg(ctx, t) -> str:
    w = _get_wraparound_info(ctx, t)
    freeze_max = ctx.guc_int("autovacuum_freeze_max_age", 200000000)
    pct = (w.xid_age / freeze_max) * 100 if w else 0
    age = w.xid_age if w else 0
    return (
        f"Table {t.schema}.{t.name} XID age = {age:,} "
        f"({pct:.0f}% of autovacuum_freeze_max_age={freeze_max:,}). "
        "Approaching transaction ID wraparound. Anti-wraparound vacuum will be forced at 100%."
    )


def _wraparound_emergency(ctx, t) -> bool:
    w = _get_wraparound_info(ctx, t)
    if w is None:
        return False
    freeze_max = ctx.guc_int("autovacuum_freeze_max_age", 200000000)
    return w.xid_age > (freeze_max * 0.9)


def _wraparound_emergency_msg(ctx, t) -> str:
    w = _get_wraparound_info(ctx, t)
    freeze_max = ctx.guc_int("autovacuum_freeze_max_age", 200000000)
    pct = (w.xid_age / freeze_max) * 100 if w else 0
    age = w.xid_age if w else 0
    remaining = max(XID_STOP_LIMIT - age, 0)
    prefix = "EMERGENCY: " if age >= XID_EMERGENCY_AGE else ""
    return (
        f"{prefix}Table {t.schema}.{t.name} XID age = {age:,} "
        f"({pct:.0f}% of autovacuum_freeze_max_age={freeze_max:,}). "
        "An anti-wraparound autovacuum is forced at 100% and will not yield to lock "
        "conflicts. If freezing cannot keep up, PostgreSQL stops assigning new "
        f"transaction IDs (all writes fail) about {remaining:,} XIDs from now. "
        "Run VACUUM FREEZE on this table and remove any xmin horizon blockers first."
    )


def _bloat_unreliable(ctx, t) -> bool:
    size = ctx.sizes.get((t.schema, t.name))
    if size is None:
        return False
    if not (size.has_variable_width_cols or size.has_expression_indexes):
        return False
    # Only qualify tables that actually show a bloat signal - the rule exists
    # to caveat bloat numbers someone is about to measure, not to annotate
    # every table containing a text column.
    total = t.n_live_tup + t.n_dead_tup
    if total == 0 or t.n_dead_tup < 5000:
        return False
    return (t.n_dead_tup / total) > 0.1


def _bloat_unreliable_msg(ctx, t) -> str:
    size = ctx.sizes.get((t.schema, t.name))
    reasons = []
    if size and size.has_variable_width_cols:
        reasons.append("variable-width columns (json/jsonb/text/bytea)")
    if size and size.has_expression_indexes:
        reasons.append("expression indexes")
    reason_str = " and ".join(reasons)
    return (
        f"Table {t.schema}.{t.name} has {reason_str}. "
        "Bloat estimates from pg_statistic-based queries may be inaccurate. "
        "Use pgstattuple for precise measurement."
    )
