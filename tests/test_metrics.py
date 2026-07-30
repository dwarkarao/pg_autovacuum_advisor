from pg_autovacuum_advisor.context import Context, GucValue
from pg_autovacuum_advisor.metrics import compute_derived_metrics
from tests.conftest import make_guc


def test_effective_cost_limit_inherited():
    ctx = Context(version_num=160000)
    ctx.gucs = {
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "3"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536"),
    }
    compute_derived_metrics(ctx)
    assert ctx.effective_cost_limit == 200


def test_effective_cost_limit_explicit():
    ctx = Context(version_num=160000)
    ctx.gucs = {
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "1000"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "3"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536"),
    }
    compute_derived_metrics(ctx)
    assert ctx.effective_cost_limit == 1000


def test_per_worker_budget():
    ctx = Context(version_num=160000)
    ctx.gucs = {
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "600"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "6"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536"),
    }
    compute_derived_metrics(ctx)
    assert ctx.effective_cost_limit == 600
    assert ctx.per_worker_budget == 100.0


def test_throughput_pg14_defaults():
    """PG14+ defaults: cost_limit=200, cost_delay=2ms, cost_page_miss=2"""
    ctx = Context(version_num=160000)
    ctx.gucs = {
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "3"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536"),
    }
    compute_derived_metrics(ctx)
    # 200/2 * 1000/2 * 8192 / 1048576 ≈ 390 MB/s
    assert 380 < ctx.read_throughput_mb_s < 400


def test_throughput_pg12_defaults():
    """PG12-13 defaults: cost_limit=200, cost_delay=2ms, cost_page_miss=10"""
    ctx = Context(version_num=120000)
    ctx.gucs = {
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "3"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "10"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "65536"),
    }
    compute_derived_metrics(ctx)
    # 200/10 * 1000/2 * 8192 / 1048576 ≈ 78 MB/s
    assert 75 < ctx.read_throughput_mb_s < 80


def test_work_mem_inherited():
    ctx = Context(version_num=170000)
    ctx.gucs = {
        "autovacuum_vacuum_cost_limit": make_guc("autovacuum_vacuum_cost_limit", "-1"),
        "vacuum_cost_limit": make_guc("vacuum_cost_limit", "200"),
        "autovacuum_vacuum_cost_delay": make_guc("autovacuum_vacuum_cost_delay", "2"),
        "vacuum_cost_delay": make_guc("vacuum_cost_delay", "0"),
        "autovacuum_max_workers": make_guc("autovacuum_max_workers", "5"),
        "vacuum_cost_page_miss": make_guc("vacuum_cost_page_miss", "2"),
        "vacuum_cost_page_dirty": make_guc("vacuum_cost_page_dirty", "20"),
        "autovacuum_work_mem": make_guc("autovacuum_work_mem", "-1"),
        "maintenance_work_mem": make_guc("maintenance_work_mem", "2097152"),  # 2GB in kB
    }
    compute_derived_metrics(ctx)
    assert ctx.effective_work_mem_mb == 2048
    assert ctx.max_av_memory_mb == 2048 * 5
