from pg_autovacuum_advisor.metrics import compute_derived_metrics
from pg_autovacuum_advisor.rules import evaluate_rules
from tests.conftest import make_guc
from tests.test_rules.test_safety import _minimal_ctx


def _ids(ctx):
    return [f.rule.id for f in evaluate_rules(ctx)]


# --- Workers ---------------------------------------------------------------

def test_g02_fires_default_workers_many_tables():
    ctx = _minimal_ctx()
    ctx.table_count = 51
    assert "G02" in _ids(ctx)


def test_g02_quiet_few_tables_or_raised_workers():
    ctx = _minimal_ctx()
    ctx.table_count = 50
    assert "G02" not in _ids(ctx)
    ctx = _minimal_ctx(autovacuum_max_workers=make_guc("autovacuum_max_workers", "6"))
    ctx.table_count = 500
    assert "G02" not in _ids(ctx)


def test_g02_caveat_mentions_pg18_reload():
    ctx = _minimal_ctx()
    ctx.table_count = 100
    g02 = next(f for f in evaluate_rules(ctx) if f.rule.id == "G02")
    assert "PG18" in g02.rule.caveats and "autovacuum_worker_slots" in g02.rule.caveats


def test_g03_more_workers_same_budget():
    ctx = _minimal_ctx(autovacuum_max_workers=make_guc("autovacuum_max_workers", "6"))
    g03 = [f for f in evaluate_rules(ctx) if f.rule.id == "G03"]
    assert len(g03) == 1
    assert "~33 cost units" in g03[0].message  # 200 / 6
    assert "autovacuum_vacuum_cost_limit = 1200" in g03[0].fix_sql


def test_g03_quiet_when_cost_limit_raised():
    ctx = _minimal_ctx(
        autovacuum_max_workers=make_guc("autovacuum_max_workers", "6"),
        autovacuum_vacuum_cost_limit=make_guc("autovacuum_vacuum_cost_limit", "1200"),
    )
    assert "G03" not in _ids(ctx)


# --- Memory ----------------------------------------------------------------

def test_g14_pg17_inherited_large_maintenance_work_mem():
    ctx = _minimal_ctx(
        version=170000,
        maintenance_work_mem=make_guc("maintenance_work_mem", str(4 * 1024 * 1024)),  # 4GB in kB
        autovacuum_max_workers=make_guc("autovacuum_max_workers", "8"),
    )
    compute_derived_metrics(ctx)
    g14 = [f for f in evaluate_rules(ctx) if f.rule.id == "G14"]
    assert len(g14) == 1
    assert "32768MB" in g14[0].message  # 4GB x 8 workers


def test_g14_version_gated_and_explicit_setting():
    big = make_guc("maintenance_work_mem", str(4 * 1024 * 1024))
    assert "G14" not in _ids(_minimal_ctx(version=160000, maintenance_work_mem=big))
    assert "G14" not in _ids(_minimal_ctx(
        version=170000, maintenance_work_mem=big,
        autovacuum_work_mem=make_guc("autovacuum_work_mem", "524288"),
    ))


def test_g15_info_only_when_inherited():
    assert "G15" in _ids(_minimal_ctx())
    assert "G15" not in _ids(_minimal_ctx(autovacuum_work_mem=make_guc("autovacuum_work_mem", "65536")))
