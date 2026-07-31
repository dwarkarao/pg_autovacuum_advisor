from pg_autovacuum_advisor.context import Context, TableSize, TableStats
from pg_autovacuum_advisor.metrics import compute_derived_metrics
from pg_autovacuum_advisor.rules import evaluate_rules
from tests.conftest import make_guc


def _ctx_with_tables(version=160000, table_count=80, **guc_overrides):
    ctx = Context(version_num=version, version_string="16.4")
    gucs = {
        "autovacuum": make_guc("autovacuum", "on"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "3"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_freeze_max_age": make_guc("autovacuum_freeze_max_age", "200000000"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536"),
        "track_counts": make_guc("track_counts", "on"),
        "autovacuum_naptime": make_guc("autovacuum_naptime", "60"),
        "autovacuum_vacuum_scale_factor": make_guc("autovacuum_vacuum_scale_factor", "0.2"),
        "autovacuum_analyze_scale_factor": make_guc("autovacuum_analyze_scale_factor", "0.1"),
        "autovacuum_vacuum_insert_scale_factor": make_guc("autovacuum_vacuum_insert_scale_factor", "0.2"),
        "vacuum_buffer_usage_limit": make_guc("vacuum_buffer_usage_limit", "2048"),
    }
    gucs.update(guc_overrides)
    ctx.gucs = gucs
    ctx.table_count = table_count
    return ctx


def test_t01_scale_factor_high_large_table():
    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="public", name="orders",
            n_live_tup=10_000_000, n_dead_tup=50_000,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("public", "orders"): TableSize(
            schema="public", name="orders",
            reltuples=10_000_000, relpages=1_000_000,
            table_bytes=8_000_000_000, total_bytes=10_000_000_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    t01 = [f for f in findings if f.rule.id == "T01"]
    assert len(t01) == 1
    assert "10,000,000" in t01[0].message
    assert "0.01" in t01[0].fix_sql


def test_t01_not_triggered_small_table():
    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="public", name="tiny",
            n_live_tup=500, n_dead_tup=10,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("public", "tiny"): TableSize(
            schema="public", name="tiny",
            reltuples=500, relpages=50,
            table_bytes=400_000, total_bytes=500_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    t01 = [f for f in findings if f.rule.id == "T01"]
    assert len(t01) == 0


def test_t06_high_dead_tuple_ratio():
    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="public", name="bloated",
            n_live_tup=100_000, n_dead_tup=50_000,  # 33% dead
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {}
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    t06 = [f for f in findings if f.rule.id == "T06"]
    assert len(t06) == 1
    assert t06[0].rule.severity == "CRITICAL"
    assert "33%" in t06[0].message


def test_g04_naptime_many_databases():
    ctx = _ctx_with_tables()
    ctx.database_count = 15
    ctx.tables = []
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    g04 = [f for f in findings if f.rule.id == "G04"]
    assert len(g04) == 1
    assert "15 databases" in g04[0].message


def test_g06_insert_vacuum_not_applicable_pg12():
    ctx = _ctx_with_tables(version=120000)
    ctx.version_string = "12.18"
    ctx.tables = []
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    g06 = [f for f in findings if f.rule.id == "G06"]
    assert len(g06) == 1
    assert "PG13" in g06[0].message


def test_t15_visibility_map_stale():
    from datetime import datetime, timezone

    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="public", name="read_heavy",
            n_live_tup=5_000_000, n_dead_tup=100,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=datetime(2026, 7, 29, tzinfo=timezone.utc),
            last_autoanalyze=None, last_vacuum=None, last_analyze=None,
            autovacuum_count=3, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("public", "read_heavy"): TableSize(
            schema="public", name="read_heavy",
            reltuples=5_000_000, relpages=50_000,
            relallvisible=10_000,  # only 20% all-visible
            table_bytes=400_000_000, total_bytes=500_000_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    t15 = [f for f in findings if f.rule.id == "T15"]
    assert len(t15) == 1
    assert "20%" in t15[0].message


def test_t15_not_triggered_when_vm_fresh():
    from datetime import datetime, timezone

    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="public", name="healthy",
            n_live_tup=5_000_000, n_dead_tup=100,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=datetime(2026, 7, 29, tzinfo=timezone.utc),
            last_autoanalyze=None, last_vacuum=None, last_analyze=None,
            autovacuum_count=3, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("public", "healthy"): TableSize(
            schema="public", name="healthy",
            reltuples=5_000_000, relpages=50_000,
            relallvisible=48_000,  # 96% all-visible
            table_bytes=400_000_000, total_bytes=500_000_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    assert not [f for f in findings if f.rule.id == "T15"]


def test_t15_not_triggered_never_vacuumed():
    """Never-vacuumed tables are T07/T10 territory; T15 requires vacuum history."""
    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="public", name="fresh_load",
            n_live_tup=5_000_000, n_dead_tup=0,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=0, autoanalyze_count=0,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("public", "fresh_load"): TableSize(
            schema="public", name="fresh_load",
            reltuples=5_000_000, relpages=50_000,
            relallvisible=0,
            table_bytes=400_000_000, total_bytes=500_000_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    assert not [f for f in findings if f.rule.id == "T15"]


def test_t07_not_triggered_manual_vacuum_only():
    """D1 regression (live RDS test): a bulk-loaded table maintained by manual
    VACUUM (vacuum_count>0) must not be reported as never-vacuumed."""
    from datetime import datetime, timezone

    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="zoo", name="cold_archive",
            n_live_tup=400_000, n_dead_tup=0,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=datetime(2026, 7, 30, tzinfo=timezone.utc), last_analyze=None,
            autovacuum_count=0, autoanalyze_count=0,
            vacuum_count=1, analyze_count=1,
        ),
    ]
    ctx.sizes = {}
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    assert not [f for f in findings if f.rule.id == "T07"]


def test_t07_t10_suppressed_when_av_disabled_per_table():
    """D2 regression: T11 owns the autovacuum_enabled=false finding; T07/T10
    must not pile on as redundant symptoms."""
    ctx = _ctx_with_tables()
    ctx.tables = [
        TableStats(
            schema="zoo", name="heavy_bloat",
            n_live_tup=200_000, n_dead_tup=100_000,
            n_ins_since_vacuum=200_000, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=0, autoanalyze_count=0,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.overrides = {("zoo", "heavy_bloat"): {"autovacuum_enabled": "false"}}
    ctx.sizes = {}
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    ids = [f.rule.id for f in findings]
    assert "T11" in ids
    assert "T06" in ids  # the dead-tuple criticality still surfaces
    assert "T07" not in ids
    assert "T10" not in ids


def test_partitioned_parent_row_is_harmless():
    """V2 regression (PG17 live test): partitioned parents appear in
    pg_stat_user_tables on PG17 with relpages=0; no rule may crash or fire."""
    ctx = _ctx_with_tables(version=170000)
    ctx.version_string = "17.10"
    ctx.tables = [
        TableStats(
            schema="zoo", name="parted",
            n_live_tup=0, n_dead_tup=0,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=0, autoanalyze_count=0,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("zoo", "parted"): TableSize(
            schema="zoo", name="parted",
            reltuples=0, relpages=0, relallvisible=0,
            table_bytes=0, total_bytes=0,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    table_findings = [f for f in findings if f.table == ("zoo", "parted")]
    assert table_findings == []
