from __future__ import annotations

from .models import Rule

BLOCKER_RULES: list[Rule] = [
    Rule(
        id="B01",
        title="xmin Horizon - Long-Running Transaction",
        pillar="BLOCKERS",
        severity="CRITICAL",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: any(
            b.xmin_age is not None
            and b.xmin_age > 1_000_000
            and b.xact_duration_seconds is not None
            and b.xact_duration_seconds > 3600
            and b.state not in ("idle in transaction", "idle in transaction (aborted)")
            and b.backend_type == "client backend"
            for b in ctx.xmin_blockers
        ),
        message=lambda ctx: _long_txn_msg(ctx),
        fix=lambda ctx: None,
        source=(
            "https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-BASICS "
            "(dead tuples cannot be removed while visible to any open transaction); "
            "https://www.postgresql.org/docs/current/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW"
        ),
        caveats=(
            "Investigate the query. Consider statement_timeout. "
            "Killing is a last resort: SELECT pg_terminate_backend(<pid>);"
        ),
    ),
    Rule(
        id="B02",
        title="xmin Horizon - Idle in Transaction",
        pillar="BLOCKERS",
        severity="CRITICAL",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: any(
            b.state in ("idle in transaction", "idle in transaction (aborted)")
            and b.xmin_age is not None
            and b.xmin_age > 500_000
            and b.state_duration_seconds is not None
            and b.state_duration_seconds > 1800
            for b in ctx.xmin_blockers
        ),
        message=lambda ctx: _idle_txn_msg(ctx),
        fix=lambda ctx: (
            "ALTER SYSTEM SET idle_in_transaction_session_timeout = '5min';\n"
            "SELECT pg_reload_conf();"
        ),
        source="https://www.postgresql.org/docs/current/runtime-config-client.html#GUC-IDLE-IN-TRANSACTION-SESSION-TIMEOUT",
    ),
    Rule(
        id="B03",
        title="xmin Horizon - Orphaned Prepared Transaction",
        pillar="BLOCKERS",
        severity="CRITICAL",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: any(
            pt.xid_age > 1_000_000 or pt.prepared_duration_seconds > 3600
            for pt in ctx.prepared_txns
        ),
        message=lambda ctx: _prepared_txn_msg(ctx),
        fix=lambda ctx: None,
        source="https://www.postgresql.org/docs/current/sql-prepare-transaction.html",
        caveats=(
            "Manual resolution required: "
            "COMMIT PREPARED '<gid>'; or ROLLBACK PREPARED '<gid>';"
        ),
    ),
    Rule(
        id="B04",
        title="xmin Horizon - Stale Replication Slot",
        pillar="BLOCKERS",
        severity="CRITICAL",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: any(
            not slot.active
            and (
                (slot.xmin_age is not None and slot.xmin_age > 1_000_000)
                or (slot.catalog_xmin_age is not None and slot.catalog_xmin_age > 1_000_000)
            )
            for slot in ctx.replication_slots
        ),
        message=lambda ctx: _stale_slot_msg(ctx),
        fix=lambda ctx: None,
        source="https://www.postgresql.org/docs/current/warm-standby.html#STREAMING-REPLICATION-SLOTS",
        caveats=(
            "Verify the consumer truly no longer needs it before dropping. "
            "Manual: SELECT pg_drop_replication_slot('<name>');"
        ),
    ),
]


def _long_txn_msg(ctx) -> str:
    worst = None
    for b in ctx.xmin_blockers:
        if (
            b.xmin_age is not None
            and b.xmin_age > 1_000_000
            and b.xact_duration_seconds is not None
            and b.xact_duration_seconds > 3600
            and b.state not in ("idle in transaction", "idle in transaction (aborted)")
            and b.backend_type == "client backend"
        ):
            if worst is None or b.xmin_age > worst.xmin_age:
                worst = b
    if worst is None:
        return ""
    hours = worst.xact_duration_seconds / 3600
    return (
        f"Long-running transaction (PID {worst.pid}, running {hours:.1f}h) is holding back "
        f"the xmin horizon by {worst.xmin_age:,} transactions. Vacuum CANNOT remove dead "
        "tuples newer than this, regardless of autovacuum tuning. All tables accumulate "
        f"bloat while this persists. Query: {worst.query_preview}"
    )


def _idle_txn_msg(ctx) -> str:
    worst = None
    for b in ctx.xmin_blockers:
        if (
            b.state in ("idle in transaction", "idle in transaction (aborted)")
            and b.xmin_age is not None
            and b.xmin_age > 500_000
            and b.state_duration_seconds is not None
            and b.state_duration_seconds > 1800
        ):
            if worst is None or b.xmin_age > worst.xmin_age:
                worst = b
    if worst is None:
        return ""
    minutes = worst.state_duration_seconds / 60
    return (
        f"Session PID {worst.pid} is idle in transaction for {minutes:.0f} minutes, "
        f"holding xmin back by {worst.xmin_age:,} transactions. This blocks vacuum "
        "across ALL tables. Set idle_in_transaction_session_timeout to prevent this."
    )


def _prepared_txn_msg(ctx) -> str:
    worst = max(ctx.prepared_txns, key=lambda pt: pt.xid_age, default=None)
    if worst is None:
        return ""
    hours = worst.prepared_duration_seconds / 3600
    return (
        f"Prepared transaction '{worst.gid}' (owner: {worst.owner}, prepared {hours:.1f}h ago, "
        f"XID age {worst.xid_age:,}) is blocking the xmin horizon. Vacuum cannot clean "
        "tuples behind this point. Commit or rollback immediately."
    )


def _stale_slot_msg(ctx) -> str:
    worst = None
    for slot in ctx.replication_slots:
        if not slot.active:
            age = max(slot.xmin_age or 0, slot.catalog_xmin_age or 0)
            if age > 1_000_000:
                if worst is None or age > max(worst.xmin_age or 0, worst.catalog_xmin_age or 0):
                    worst = slot
    if worst is None:
        return ""
    age = max(worst.xmin_age or 0, worst.catalog_xmin_age or 0)
    return (
        f"Inactive replication slot '{worst.slot_name}' (type: {worst.slot_type}) is holding "
        f"back xmin by {age:,} transactions. This blocks vacuum cleanup cluster-wide. "
        "Drop if no longer needed."
    )
