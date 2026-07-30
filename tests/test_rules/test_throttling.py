from pg_autovacuum_advisor.context import Context, TableSize, TableStats
from pg_autovacuum_advisor.metrics import compute_derived_metrics
from pg_autovacuum_advisor.rules import evaluate_rules
from tests.conftest import make_guc


def _ctx_with_large_tables(version=160000, **guc_overrides):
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
    ctx.table_count = 80
    ctx.tables = [
        TableStats(
            schema="public", name="huge",
            n_live_tup=100_000_000, n_dead_tup=5000,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("public", "huge"): TableSize(
            schema="public", name="huge",
            reltuples=100_000_000, relpages=10_000_000,
            table_bytes=80_000_000_000, total_bytes=100_000_000_000,
            has_variable_width_cols=False, has_expression_indexes=False,
        ),
    }
    compute_derived_metrics(ctx)
    return ctx


def test_g11_cost_limit_low_with_large_data():
    ctx = _ctx_with_large_tables()
    findings = evaluate_rules(ctx)
    g11 = [f for f in findings if f.rule.id == "G11"]
    assert len(g11) == 1
    assert "cost_limit=200" in g11[0].message
    assert "1000-2000" in g11[0].message


def test_g11_not_triggered_with_high_cost_limit():
    ctx = _ctx_with_large_tables(
        autovacuum_vacuum_cost_limit=make_guc("autovacuum_vacuum_cost_limit", "1000")
    )
    findings = evaluate_rules(ctx)
    g11 = [f for f in findings if f.rule.id == "G11"]
    assert len(g11) == 0


def test_g13_effective_throughput_low():
    """Pre-PG14 with cost_page_miss=10 and large data → throughput ~78 MB/s"""
    ctx = _ctx_with_large_tables(
        version=130000,
        vacuum_cost_page_miss=make_guc("vacuum_cost_page_miss", "10"),
    )
    ctx.version_string = "13.12"
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    g13 = [f for f in findings if f.rule.id == "G13"]
    assert len(g13) == 1
    assert "MB/s" in g13[0].message


def test_g10_cost_delay_zero():
    ctx = _ctx_with_large_tables(
        autovacuum_vacuum_cost_delay=make_guc(
            "autovacuum_vacuum_cost_delay", "0", source="configuration file"
        ),
    )
    findings = evaluate_rules(ctx)
    g10 = [f for f in findings if f.rule.id == "G10"]
    assert len(g10) == 1
    assert "write storms" in g10[0].message.lower()


def test_g19_wal_churn_corroboration():
    ctx = _ctx_with_large_tables()
    ctx.pgss_installed = True
    ctx.pgss_total_wal_bytes = 10_000_000_000   # 10 GB
    ctx.pgss_upd_del_wal_bytes = 7_000_000_000  # 70% from UPDATE/DELETE
    findings = evaluate_rules(ctx)
    g19 = [f for f in findings if f.rule.id == "G19"]
    assert len(g19) == 1
    assert "70%" in g19[0].message
    assert g19[0].fix_sql is None


def test_g19_skipped_without_pgss():
    ctx = _ctx_with_large_tables()
    assert ctx.pgss_installed is False
    findings = evaluate_rules(ctx)
    assert not [f for f in findings if f.rule.id == "G19"]


def test_g19_skipped_when_cost_limit_already_raised():
    ctx = _ctx_with_large_tables(
        autovacuum_vacuum_cost_limit=make_guc("autovacuum_vacuum_cost_limit", "1000")
    )
    ctx.pgss_installed = True
    ctx.pgss_total_wal_bytes = 10_000_000_000
    ctx.pgss_upd_del_wal_bytes = 7_000_000_000
    findings = evaluate_rules(ctx)
    assert not [f for f in findings if f.rule.id == "G19"]


def test_g19_skipped_on_read_mostly_workload():
    ctx = _ctx_with_large_tables()
    ctx.pgss_installed = True
    ctx.pgss_total_wal_bytes = 10_000_000_000
    ctx.pgss_upd_del_wal_bytes = 1_000_000_000  # only 10%
    findings = evaluate_rules(ctx)
    assert not [f for f in findings if f.rule.id == "G19"]
