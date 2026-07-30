from __future__ import annotations

from .models import Rule

THROTTLING_RULES: list[Rule] = [
    Rule(
        id="G09",
        title="Cost Delay High (Pre-PG12 Default)",
        pillar="THROTTLING",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=119999,
        condition=lambda ctx: ctx.effective_cost_delay_ms >= 20,
        message=lambda ctx: (
            f"autovacuum_vacuum_cost_delay={ctx.effective_cost_delay_ms}ms - the pre-PG12 "
            "default calibrated for spinning disks. On SSD/NVMe this makes vacuum run ~10x "
            f"slower than necessary. Estimated read throughput: "
            f"{ctx.read_throughput_mb_s:.0f} MB/s."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET autovacuum_vacuum_cost_delay = '2ms';\n"
            "SELECT pg_reload_conf();"
        ),
        source="https://www.postgresql.org/docs/12/release-12.html - default changed from 20ms to 2ms in PG12",
    ),
    Rule(
        id="G10",
        title="Cost Delay Zero - Write Storm Risk",
        pillar="THROTTLING",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_float("autovacuum_vacuum_cost_delay", 2) == 0
            and ctx.gucs.get("autovacuum_vacuum_cost_delay") is not None
            and ctx.gucs["autovacuum_vacuum_cost_delay"].source != "default"
        ),
        message=lambda ctx: (
            "autovacuum_vacuum_cost_delay=0 removes ALL throttling. Autovacuum workers will "
            "consume as much I/O as available. This can cause write storms and saturate "
            "network-attached storage (EBS, etc). Consider 1-2ms instead of 0."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET autovacuum_vacuum_cost_delay = '2ms';\n"
            "SELECT pg_reload_conf();"
        ),
        source=(
            "community heuristic - https://ardentperf.com/2026/04/12/zero-autovacuum-vacuum-cost-delay-write-storms-and-you/; "
            "https://www.postgresql.org/docs/current/runtime-config-resource.html#RUNTIME-CONFIG-RESOURCE-VACUUM-COST"
        ),
        caveats="0 may be acceptable on dedicated NVMe with no shared storage, but is risky on cloud block storage.",
    ),
    Rule(
        id="G11",
        title="Cost Limit Default Low",
        pillar="THROTTLING",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            ctx.effective_cost_limit <= 200
            and ctx.total_table_bytes > 10_000_000_000
            and ctx.effective_cost_delay_ms > 0
        ),
        message=lambda ctx: (
            f"Effective autovacuum cost_limit={ctx.effective_cost_limit} (default 200). "
            f"Combined with {ctx.guc_int('autovacuum_max_workers', 3)} workers, each gets "
            f"~{ctx.per_worker_budget:.0f} cost/cycle. Estimated total read throughput: "
            f"{ctx.read_throughput_mb_s:.0f} MB/s. "
            f"For {ctx.total_table_bytes / (1024**3):.1f}GB of data, "
            "raising to 1000-2000 is recommended."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET autovacuum_vacuum_cost_limit = 1000;\n"
            "SELECT pg_reload_conf();"
        ),
        source=(
            "community heuristic - https://www.enterprisedb.com/blog/autovacuum-tuning-basics "
            "(recommends 1000-2000 for production); "
            "https://postgres.fm/episodes/autovacuum; "
            "https://www.postgresql.org/docs/current/runtime-config-resource.html#RUNTIME-CONFIG-RESOURCE-VACUUM-COST"
        ),
    ),
    Rule(
        id="G12",
        title="Cost Page Miss Old Default",
        pillar="THROTTLING",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=139999,
        condition=lambda ctx: ctx.guc_int("vacuum_cost_page_miss", 10) >= 10,
        message=lambda ctx: (
            f"vacuum_cost_page_miss={ctx.guc_int('vacuum_cost_page_miss', 10)} "
            "(pre-PG14 default). On SSD/NVMe, disk reads are nearly as cheap as buffer hits. "
            "This over-penalizes reads, limiting vacuum throughput. PG14+ defaults to 2. "
            "Consider lowering manually."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET vacuum_cost_page_miss = 2;\n"
            "SELECT pg_reload_conf();"
        ),
        source="https://www.postgresql.org/docs/14/release-14.html - changed from 10 to 2",
        caveats="Also affects manual VACUUM cost accounting, not just autovacuum.",
    ),
    Rule(
        id="G13",
        title="Effective Throughput Low",
        pillar="THROTTLING",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            0 < ctx.read_throughput_mb_s < 100
            and ctx.total_table_bytes > 50_000_000_000
        ),
        message=lambda ctx: (
            f"Estimated autovacuum read throughput: {ctx.read_throughput_mb_s:.0f} MB/s "
            f"(shared across {ctx.guc_int('autovacuum_max_workers', 3)} workers). "
            f"With {ctx.total_table_bytes / (1024**3):.1f}GB of table data, vacuum may never "
            "keep up with write churn. Increase by raising cost_limit or lowering cost_delay."
        ),
        fix=lambda ctx: _throughput_fix(ctx),
        source=(
            "community heuristic - throughput formula derived from "
            "https://www.postgresql.org/docs/current/runtime-config-resource.html#RUNTIME-CONFIG-RESOURCE-VACUUM-COST; "
            "https://www.enterprisedb.com/blog/autovacuum-tuning-basics"
        ),
    ),
    Rule(
        id="G18",
        title="Buffer Usage Limit Low",
        pillar="THROTTLING",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=160000,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_int("vacuum_buffer_usage_limit", 256) <= 256
            and any(s.table_bytes > 10_000_000_000 for s in ctx.sizes.values())
        ),
        message=lambda ctx: (
            f"vacuum_buffer_usage_limit={ctx.guc_int('vacuum_buffer_usage_limit', 256)}kB. "
            f"Large tables ({sum(1 for s in ctx.sizes.values() if s.table_bytes > 10_000_000_000)} "
            "tables >10GB) may cause vacuum to thrash through a tiny ring buffer. "
            "PG17 raised the default to 2MB. Consider increasing."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET vacuum_buffer_usage_limit = '2MB';\n"
            "SELECT pg_reload_conf();"
        ),
        source="https://www.postgresql.org/docs/16/runtime-config-resource.html",
    ),
    Rule(
        id="G19",
        title="Write-Heavy Workload Confirmed by WAL Stats",
        pillar="THROTTLING",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=130000,
        pg_max=0,
        condition=lambda ctx: (
            ctx.pgss_installed
            and ctx.pgss_total_wal_bytes is not None
            and ctx.pgss_total_wal_bytes > 1_000_000_000
            and ctx.pgss_upd_del_wal_bytes is not None
            and (ctx.pgss_upd_del_wal_bytes / ctx.pgss_total_wal_bytes) > 0.5
            and ctx.effective_cost_limit <= 200
        ),
        message=lambda ctx: (
            f"pg_stat_statements shows "
            f"{ctx.pgss_upd_del_wal_bytes / ctx.pgss_total_wal_bytes * 100:.0f}% of WAL "
            f"({ctx.pgss_upd_del_wal_bytes / (1024**3):.1f} GB of "
            f"{ctx.pgss_total_wal_bytes / (1024**3):.1f} GB since stats reset) comes from "
            "UPDATE/DELETE statements. This workload generates dead tuples at a high rate, "
            "but autovacuum is still on the default cost budget. This strengthens the case "
            "for raising cost_limit and lowering per-table scale factors on hot tables."
        ),
        fix=lambda ctx: None,
        source=(
            "https://www.postgresql.org/docs/current/pgstatstatements.html (wal_bytes, PG13+); "
            "https://www.postgresql.org/docs/current/routine-vacuuming.html#VACUUM-BASICS "
            "(UPDATE/DELETE produce dead row versions that only vacuum reclaims)"
        ),
        caveats=(
            "Corroborating signal only: WAL is attributed to statements, not tables, and "
            "counters are cumulative since the last pg_stat_statements reset. Use "
            "pg_stat_user_tables dead-tuple counts for per-table decisions."
        ),
    ),
    Rule(
        id="T12",
        title="Per-Table Cost Limit Exempt",
        pillar="THROTTLING",
        severity="INFO",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: ctx.table_has_cost_override(t.schema, t.name)[0],
        message=lambda ctx, t: (
            f"Table {t.schema}.{t.name} has per-table cost settings "
            f"({ctx.table_has_cost_override(t.schema, t.name)[1]}). "
            "Its autovacuum worker operates with an INDEPENDENT budget, exempt from global "
            "cost sharing. This can be intentional (dedicate budget to hot table) or a footgun "
            "(unbounded I/O from one table)."
        ),
        fix=lambda ctx, t: None,
        source=(
            "https://www.postgresql.org/docs/current/routine-vacuuming.html#AUTOVACUUM "
            "(workers with per-table cost settings 'are not considered in the balancing "
            "algorithm')"
        ),
    ),
    Rule(
        id="T14",
        title="Long-Running Vacuum",
        pillar="THROTTLING",
        severity="INFO",
        applies_to="TABLE",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx, t: _long_running_vacuum(ctx, t),
        message=lambda ctx, t: _long_running_vacuum_msg(ctx, t),
        fix=lambda ctx, t: None,
        source="https://www.postgresql.org/docs/current/progress-reporting.html#VACUUM-PROGRESS-REPORTING",
    ),
]


def _throughput_fix(ctx) -> str:
    cost_page_miss = ctx.guc_int("vacuum_cost_page_miss", 10)
    # Target ~400 MB/s
    target_pages_per_sec = 400 * 1024 * 1024 / 8192
    delay = ctx.effective_cost_delay_ms if ctx.effective_cost_delay_ms > 0 else 2
    cycles_per_sec = 1000 / delay
    needed_limit = int(target_pages_per_sec / cycles_per_sec * cost_page_miss)
    needed_limit = max(needed_limit, 1000)
    needed_limit = min(needed_limit, 10000)
    return (
        f"ALTER SYSTEM SET autovacuum_vacuum_cost_limit = {needed_limit};\n"
        "SELECT pg_reload_conf();"
    )


def _long_running_vacuum(ctx, t) -> bool:
    for rv in ctx.running_vacuums:
        if t.name in rv.table_name:
            if rv.duration_seconds > 3600 and rv.heap_blks_total > 0:
                progress = rv.heap_blks_scanned / rv.heap_blks_total
                if progress < 0.5:
                    return True
    return False


def _long_running_vacuum_msg(ctx, t) -> str:
    for rv in ctx.running_vacuums:
        if t.name in rv.table_name:
            if rv.duration_seconds > 3600 and rv.heap_blks_total > 0:
                progress = rv.heap_blks_scanned / rv.heap_blks_total
                hours = rv.duration_seconds / 3600
                return (
                    f"Table {rv.table_name}: vacuum PID {rv.pid} running for "
                    f"{hours:.1f}h, only {progress*100:.0f}% through heap. "
                    f"Phase: {rv.phase}. This may indicate throttling is too aggressive "
                    "or the table is very large."
                )
    return ""
