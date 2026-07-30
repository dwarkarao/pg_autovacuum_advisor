from __future__ import annotations

from .context import Context


def compute_derived_metrics(ctx: Context) -> None:
    """Compute all derived metrics and update the context in place."""
    _compute_effective_cost_limit(ctx)
    _compute_effective_cost_delay(ctx)
    _compute_per_worker_budget(ctx)
    _compute_throughput(ctx)
    _compute_effective_work_mem(ctx)
    _compute_max_av_memory(ctx)
    _compute_xmin_horizon_age(ctx)
    _compute_total_table_bytes(ctx)


def _compute_effective_cost_limit(ctx: Context) -> None:
    av_cost_limit = ctx.guc_int("autovacuum_vacuum_cost_limit", -1)
    if av_cost_limit != -1:
        ctx.effective_cost_limit = av_cost_limit
    else:
        ctx.effective_cost_limit = ctx.guc_int("vacuum_cost_limit", 200)


def _compute_effective_cost_delay(ctx: Context) -> None:
    av_cost_delay = ctx.guc_float("autovacuum_vacuum_cost_delay", -1)
    if av_cost_delay != -1:
        ctx.effective_cost_delay_ms = av_cost_delay
    else:
        ctx.effective_cost_delay_ms = ctx.guc_float("vacuum_cost_delay", 0)
    # If delay is 0 (unthrottled), treat as a very small number for throughput calc
    if ctx.effective_cost_delay_ms <= 0:
        ctx.effective_cost_delay_ms = 0.0


def _compute_per_worker_budget(ctx: Context) -> None:
    workers = ctx.guc_int("autovacuum_max_workers", 3)
    if workers > 0:
        ctx.per_worker_budget = ctx.effective_cost_limit / workers
    else:
        ctx.per_worker_budget = ctx.effective_cost_limit


def _compute_throughput(ctx: Context) -> None:
    cost_page_miss = ctx.guc_int("vacuum_cost_page_miss", 10)
    cost_page_dirty = ctx.guc_int("vacuum_cost_page_dirty", 20)

    if ctx.effective_cost_delay_ms > 0 and cost_page_miss > 0:
        pages_per_cycle = ctx.effective_cost_limit / cost_page_miss
        cycles_per_second = 1000.0 / ctx.effective_cost_delay_ms
        pages_per_second = pages_per_cycle * cycles_per_second
        ctx.read_throughput_mb_s = pages_per_second * 8192 / (1024 * 1024)
    else:
        # Unthrottled — throughput is disk-bound, we can't estimate
        ctx.read_throughput_mb_s = -1  # signals "unthrottled"

    if ctx.effective_cost_delay_ms > 0 and cost_page_dirty > 0:
        dirty_per_cycle = ctx.effective_cost_limit / cost_page_dirty
        cycles_per_second = 1000.0 / ctx.effective_cost_delay_ms
        dirty_per_second = dirty_per_cycle * cycles_per_second
        ctx.write_throughput_mb_s = dirty_per_second * 8192 / (1024 * 1024)
    else:
        ctx.write_throughput_mb_s = -1


def _compute_effective_work_mem(ctx: Context) -> None:
    # Both autovacuum_work_mem and maintenance_work_mem report in kB via pg_settings
    av_work_mem = ctx.guc_int("autovacuum_work_mem", -1)
    if av_work_mem != -1:
        ctx.effective_work_mem_mb = av_work_mem // 1024
    else:
        maint_mem = ctx.guc_int("maintenance_work_mem", 65536)
        ctx.effective_work_mem_mb = maint_mem // 1024


def _compute_max_av_memory(ctx: Context) -> None:
    workers = ctx.guc_int("autovacuum_max_workers", 3)
    ctx.max_av_memory_mb = ctx.effective_work_mem_mb * workers


def _compute_xmin_horizon_age(ctx: Context) -> None:
    ages = []
    for blocker in ctx.xmin_blockers:
        if blocker.xmin_age is not None:
            ages.append(blocker.xmin_age)
        if blocker.xid_age is not None:
            ages.append(blocker.xid_age)
    for txn in ctx.prepared_txns:
        ages.append(txn.xid_age)
    for slot in ctx.replication_slots:
        if slot.xmin_age is not None:
            ages.append(slot.xmin_age)
        if slot.catalog_xmin_age is not None:
            ages.append(slot.catalog_xmin_age)
    ctx.xmin_horizon_age = max(ages) if ages else None


def _compute_total_table_bytes(ctx: Context) -> None:
    ctx.total_table_bytes = sum(s.table_bytes for s in ctx.sizes.values())
