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
            xid_age=190_000_000,  # 95% of 200M: forced anti-wraparound territory
            mxid_age=100_000_000,
            reltuples=1_000_000,
            table_bytes=1_000_000_000,
        ),
    ]
    findings = evaluate_rules(ctx)
    t05 = [f for f in findings if f.rule.id == "T05"]
    assert len(t05) == 1
    msg = t05[0].message
    # 190M is far from the ~2.1B stop limit: factual, not "EMERGENCY", and it
    # must state the real remaining distance rather than claim imminent read-only.
    assert "EMERGENCY" not in msg
    assert "read-only" not in msg
    assert f"{2**31 - 3_000_000 - 190_000_000:,}" in msg
    assert t05[0].fix_sql == "VACUUM FREEZE public.big_table;"

    # Past the default vacuum_failsafe_age (1.6B) it is a genuine emergency.
    ctx.wraparound[0].xid_age = 1_700_000_000
    t05 = [f for f in evaluate_rules(ctx) if f.rule.id == "T05"]
    assert t05[0].message.startswith("EMERGENCY: ")


def test_t13_requires_bloat_signal():
    """D3 regression (live RDS test): text/jsonb columns alone must not fire
    T13; it fires only when a bloat signal makes measurement relevant."""
    ctx = _minimal_ctx()
    from pg_autovacuum_advisor.context import TableSize

    ctx.tables = [
        TableStats(
            schema="zoo", name="clean_text_table",
            n_live_tup=150_000, n_dead_tup=100,   # no bloat signal
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=1, autoanalyze_count=1,
            vacuum_count=0, analyze_count=0,
        ),
        TableStats(
            schema="zoo", name="bloated_text_table",
            n_live_tup=200_000, n_dead_tup=100_000,  # 33% dead
            n_ins_since_vacuum=0, n_mod_since_analyze=0,
            last_autovacuum=None, last_autoanalyze=None,
            last_vacuum=None, last_analyze=None,
            autovacuum_count=0, autoanalyze_count=0,
            vacuum_count=0, analyze_count=0,
        ),
    ]
    ctx.sizes = {
        ("zoo", "clean_text_table"): TableSize(
            schema="zoo", name="clean_text_table",
            reltuples=150_000, relpages=2898, relallvisible=2898,
            table_bytes=23_000_000, total_bytes=30_000_000,
            has_variable_width_cols=True, has_expression_indexes=True,
        ),
        ("zoo", "bloated_text_table"): TableSize(
            schema="zoo", name="bloated_text_table",
            reltuples=200_000, relpages=6667, relallvisible=0,
            table_bytes=54_000_000, total_bytes=60_000_000,
            has_variable_width_cols=True, has_expression_indexes=False,
        ),
    }
    from pg_autovacuum_advisor.metrics import compute_derived_metrics
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    t13_tables = [f.table[1] for f in findings if f.rule.id == "T13"]
    assert "clean_text_table" not in t13_tables
    assert "bloated_text_table" in t13_tables
