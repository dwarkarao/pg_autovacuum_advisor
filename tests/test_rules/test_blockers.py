from pg_autovacuum_advisor.context import (
    Context,
    PreparedTxn,
    ReplicationSlot,
    XminBlocker,
)
from pg_autovacuum_advisor.metrics import compute_derived_metrics
from pg_autovacuum_advisor.rules import evaluate_rules
from tests.conftest import make_guc


def _minimal_ctx():
    ctx = Context(version_num=160000, version_string="16.4")
    ctx.gucs = {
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
        "autovacuum_vacuum_insert_scale_factor": make_guc(
            "autovacuum_vacuum_insert_scale_factor", "0.2"
        ),
    }
    ctx.table_count = 10
    compute_derived_metrics(ctx)
    return ctx


def _blocker(pid=100, state="active", backend_type="client backend",
             xmin_age=None, xid_age=None, xact_s=None, state_s=None, query="SELECT 1"):
    return XminBlocker(
        pid=pid, state=state, backend_type=backend_type,
        xmin_age=xmin_age, xid_age=xid_age,
        xact_duration_seconds=xact_s, state_duration_seconds=state_s,
        query_preview=query,
    )


def test_b01_long_running_transaction():
    ctx = _minimal_ctx()
    ctx.xmin_blockers = [
        _blocker(pid=555, xmin_age=2_000_000, xact_s=7200, query="SELECT big_report()"),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b01 = [f for f in findings if f.rule.id == "B01"]
    assert len(b01) == 1
    assert b01[0].rule.severity == "CRITICAL"
    assert "555" in b01[0].message
    assert "2,000,000" in b01[0].message


def test_b01_ignores_autovacuum_workers():
    """An anti-wraparound autovacuum can itself hold an old xmin — that's not a
    client problem and must not fire B01."""
    ctx = _minimal_ctx()
    ctx.xmin_blockers = [
        _blocker(pid=555, backend_type="autovacuum worker",
                 xmin_age=2_000_000, xact_s=7200, query="autovacuum: VACUUM public.huge"),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b01 = [f for f in findings if f.rule.id == "B01"]
    assert len(b01) == 0


def test_b01_not_triggered_short_transaction():
    ctx = _minimal_ctx()
    ctx.xmin_blockers = [
        _blocker(xmin_age=500, xact_s=10),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b01 = [f for f in findings if f.rule.id == "B01"]
    assert len(b01) == 0


def test_b02_idle_in_transaction():
    ctx = _minimal_ctx()
    ctx.xmin_blockers = [
        _blocker(pid=777, state="idle in transaction",
                 xmin_age=800_000, xact_s=4000, state_s=3600),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b02 = [f for f in findings if f.rule.id == "B02"]
    assert len(b02) == 1
    assert "777" in b02[0].message
    assert "idle_in_transaction_session_timeout" in b02[0].fix_sql


def test_b03_orphaned_prepared_transaction():
    ctx = _minimal_ctx()
    ctx.prepared_txns = [
        PreparedTxn(gid="stuck_2pc_txn", owner="app_user",
                    xid_age=5_000_000, prepared_duration_seconds=86400),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b03 = [f for f in findings if f.rule.id == "B03"]
    assert len(b03) == 1
    assert "stuck_2pc_txn" in b03[0].message


def test_b04_stale_inactive_slot():
    ctx = _minimal_ctx()
    ctx.replication_slots = [
        ReplicationSlot(slot_name="old_debezium", slot_type="logical", active=False,
                        database="mydb", xmin_age=None, catalog_xmin_age=3_000_000),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b04 = [f for f in findings if f.rule.id == "B04"]
    assert len(b04) == 1
    assert "old_debezium" in b04[0].message


def test_b04_active_slot_not_flagged():
    ctx = _minimal_ctx()
    ctx.replication_slots = [
        ReplicationSlot(slot_name="healthy_replica", slot_type="physical", active=True,
                        database=None, xmin_age=3_000_000, catalog_xmin_age=None),
    ]
    compute_derived_metrics(ctx)
    findings = evaluate_rules(ctx)
    b04 = [f for f in findings if f.rule.id == "B04"]
    assert len(b04) == 0


def test_xmin_horizon_age_metric():
    ctx = _minimal_ctx()
    ctx.xmin_blockers = [_blocker(xmin_age=100_000)]
    ctx.prepared_txns = [
        PreparedTxn(gid="g1", owner="u", xid_age=900_000, prepared_duration_seconds=60)
    ]
    ctx.replication_slots = [
        ReplicationSlot(slot_name="s", slot_type="logical", active=False,
                        database="d", xmin_age=None, catalog_xmin_age=500_000),
    ]
    compute_derived_metrics(ctx)
    assert ctx.xmin_horizon_age == 900_000
