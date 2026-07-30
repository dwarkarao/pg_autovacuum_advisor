from pg_autovacuum_advisor.context import Context, TableStats, WraparoundInfo
from pg_autovacuum_advisor.metrics import compute_derived_metrics
from pg_autovacuum_advisor.rules import evaluate_rules
from tests.conftest import make_guc


def _minimal_ctx(version=160000, **guc_overrides):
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
    }
    gucs.update(guc_overrides)
    ctx.gucs = gucs
    ctx.table_count = 10
    compute_derived_metrics(ctx)
    return ctx


def test_g01_autovacuum_disabled():
    ctx = _minimal_ctx(autovacuum=make_guc("autovacuum", "off"))
    findings = evaluate_rules(ctx)
    g01 = [f for f in findings if f.rule.id == "G01"]
    assert len(g01) == 1
    assert g01[0].rule.severity == "CRITICAL"
    assert "disabled" in g01[0].message.lower()


def test_g01_not_triggered_when_on():
    ctx = _minimal_ctx()
    findings = evaluate_rules(ctx)
    g01 = [f for f in findings if f.rule.id == "G01"]
    assert len(g01) == 0


def test_g17_track_counts_disabled():
    ctx = _minimal_ctx(track_counts=make_guc("track_counts", "off"))
    findings = evaluate_rules(ctx)
    g17 = [f for f in findings if f.rule.id == "G17"]
    assert len(g17) == 1
    assert g17[0].rule.severity == "CRITICAL"


def test_g16_failsafe_not_available_pg13():
    ctx = _minimal_ctx(version=130000)
    ctx.version_string = "13.12"
    findings = evaluate_rules(ctx)
    g16 = [f for f in findings if f.rule.id == "G16"]
    assert len(g16) == 1
    assert g16[0].rule.severity == "INFO"


def test_g16_not_triggered_pg14():
    ctx = _minimal_ctx(version=140000)
    findings = evaluate_rules(ctx)
    g16 = [f for f in findings if f.rule.id == "G16"]
    assert len(g16) == 0


def test_t04_wraparound_danger():
    ctx = _minimal_ctx()
    ctx.tables = [
        TableStats(
            schema="public", name="big_table",
            n_live_tup=1_000_000, n_dead_tup=1000,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.wraparound = [
        WraparoundInfo(
            schema="public", name="big_table",
            xid_age=160_000_000,  # 80% of 200M
            mxid_age=100_000_000,
            reltuples=1_000_000,
            table_bytes=1_000_000_000,
        ),
    ]
    findings = evaluate_rules(ctx)
    t04 = [f for f in findings if f.rule.id == "T04"]
    assert len(t04) == 1
    assert t04[0].rule.severity == "CRITICAL"
    assert "160,000,000" in t04[0].message


def test_t05_wraparound_emergency():
    ctx = _minimal_ctx()
    ctx.tables = [
        TableStats(
            schema="public", name="big_table",
            n_live_tup=1_000_000, n_dead_tup=1000,
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.wraparound = [
        WraparoundInfo(
            schema="public", name="big_table",
            xid_age=190_000_000,  # 95% of 200M — emergency!
            mxid_age=100_000_000,
            reltuples=1_000_000,
            table_bytes=1_000_000_000,
        ),
    ]
    findings = evaluate_rules(ctx)
    t05 = [f for f in findings if f.rule.id == "T05"]
    assert len(t05) == 1
    assert "EMERGENCY" in t05[0].message
