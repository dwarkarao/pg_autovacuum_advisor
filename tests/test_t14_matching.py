"""T14 must attribute a running vacuum to exactly one table (regression)."""
from pg_autovacuum_advisor.context import RunningVacuum, TableStats
from pg_autovacuum_advisor.rules import evaluate_rules
from tests.test_rules.test_safety import _minimal_ctx


def _t(schema, name):
    return TableStats(schema, name, 1_000_000, 0, 0, 0, None, None, None, None, 1, 1, 0, 0)


def test_t14_does_not_match_substring_names():
    ctx = _minimal_ctx()
    ctx.tables = [_t("zoo", "hot_dml"), _t("zoo", "tuned_hot_dml")]
    ctx.running_vacuums = [RunningVacuum(
        pid=42, table_name="zoo.tuned_hot_dml", phase="scanning heap",
        heap_blks_scanned=10, heap_blks_total=1000, index_vacuum_count=0,
        duration_seconds=7200, schema="zoo", name="tuned_hot_dml",
    )]
    t14 = [f.table for f in evaluate_rules(ctx) if f.rule.id == "T14"]
    assert t14 == [("zoo", "tuned_hot_dml")]


def test_t14_same_name_different_schema():
    ctx = _minimal_ctx()
    ctx.tables = [_t("a", "orders"), _t("b", "orders")]
    ctx.running_vacuums = [RunningVacuum(
        pid=1, table_name="b.orders", phase="scanning heap",
        heap_blks_scanned=1, heap_blks_total=100, index_vacuum_count=0,
        duration_seconds=4000, schema="b", name="orders",
    )]
    assert [f.table for f in evaluate_rules(ctx) if f.rule.id == "T14"] == [("b", "orders")]
