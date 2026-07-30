from __future__ import annotations

import pytest

from pg_autovacuum_advisor.context import (
    Context,
    GucValue,
    PreparedTxn,
    ReplicationSlot,
    TableSize,
    TableStats,
    WraparoundInfo,
    XminBlocker,
)
from pg_autovacuum_advisor.metrics import compute_derived_metrics


def make_guc(name, setting, unit=None, source="default", context="sighup"):
    return GucValue(
        name=name,
        setting=setting,
        unit=unit,
        boot_val=setting,
        reset_val=setting,
        source=source,
        context=context,
    )


@pytest.fixture
def pg16_default_ctx() -> Context:
    """A PG16 context with all defaults and some realistic tables."""
    ctx = Context(version_num=160000, version_string="16.4")
    ctx.gucs = {
        "autovacuum": make_guc("autovacuum", "on"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "3"),
        "autovacuum_naptime": make_guc("autovacuum_naptime", "60", "s"),
        "autovacuum_vacuum_threshold": make_guc("autovacuum_vacuum_threshold", "50"),
        "autovacuum_vacuum_scale_factor": make_guc("autovacuum_vacuum_scale_factor", "0.2"),
        "autovacuum_vacuum_insert_threshold": make_guc("autovacuum_vacuum_insert_threshold", "1000"),
        "autovacuum_vacuum_insert_scale_factor": make_guc("autovacuum_vacuum_insert_scale_factor", "0.2"),
        "autovacuum_analyze_threshold": make_guc("autovacuum_analyze_threshold", "50"),
        "autovacuum_analyze_scale_factor": make_guc("autovacuum_analyze_scale_factor", "0.1"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2", "ms"),
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "autovacuum_freeze_max_age": make_guc("autovacuum_freeze_max_age", "200000000"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1", "kB"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0", "ms"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "vacuum_cost_page_hit": make_guc("vacuum_cost_page_hit", "1"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "vacuum_buffer_usage_limit": make_guc("vacuum_buffer_usage_limit", "2048", "kB"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536", "kB"),
        "track_counts": make_guc("track_counts", "on"),
    }
    ctx.database_count = 1
    ctx.table_count = 80

    # Add some realistic tables
    ctx.tables = [
        TableStats(
            schema="public", name="orders",
            n_live_tup=5_000_000, n_dead_tup=100_000,
            n_ins_since_vacuum=200_000, n_mod_since_analyze=50_000,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=5, autoanalyze_count=3,
            vacuum_count=0, analyze_count=0,
        ),
        TableStats(
            schema="public", name="events",
            n_live_tup=50_000_000, n_dead_tup=500,
            n_ins_since_vacuum=2_000_000, n_mod_since_analyze=1_000,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=2, autoanalyze_count=2,
            vacuum_count=0, analyze_count=0,
        ),
        TableStats(
            schema="public", name="small_table",
            n_live_tup=500, n_dead_tup=10,
            n_ins_since_vacuum=100, n_mod_since_analyze=20,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]

    ctx.sizes = {
        ("public", "orders"): TableSize(
            schema="public", name="orders",
            reltuples=5_000_000, relpages=500_000,
            table_bytes=4_000_000_000, total_bytes=6_000_000_000,
            has_variable_width_cols=True, has_expression_indexes=False,
        ),
        ("public", "events"): TableSize(
            schema="public", name="events",
            reltuples=50_000_000, relpages=5_000_000,
            table_bytes=40_000_000_000, total_bytes=60_000_000_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
        ("public", "small_table"): TableSize(
            schema="public", name="small_table",
            reltuples=500, relpages=50,
            table_bytes=400_000, total_bytes=500_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }

    compute_derived_metrics(ctx)
    return ctx
