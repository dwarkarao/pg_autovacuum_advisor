"""Rule engine: version gating, skip handling, and error reporting."""
from pg_autovacuum_advisor.context import TableStats
from pg_autovacuum_advisor.rules import ALL_RULES, applicable_rules, evaluate_rules
from pg_autovacuum_advisor.rules.models import Rule
from tests.test_rules.test_safety import _minimal_ctx


def test_rule_ids_unique_and_well_formed():
    ids = [r.id for r in ALL_RULES]
    assert len(ids) == len(set(ids)) == 38
    for r in ALL_RULES:
        assert r.pillar in {"WORKERS", "FREQUENCY", "THROTTLING", "MEMORY", "BLOCKERS", "SAFETY"}
        assert r.severity in {"CRITICAL", "WARNING", "INFO"}
        assert r.applies_to in {"GLOBAL", "TABLE"}
        assert r.source, f"{r.id} must cite a source"


def test_skip_rules():
    ctx = _minimal_ctx()
    assert "G15" in [f.rule.id for f in evaluate_rules(ctx)]
    assert "G15" not in [f.rule.id for f in evaluate_rules(ctx, skip_rules={"G15"})]
    assert all(r.id != "G15" for r in applicable_rules(ctx, {"G15"}))


def test_applicable_rules_respects_version():
    assert "G16" in [r.id for r in applicable_rules(_minimal_ctx(version=130000))]
    assert "G16" not in [r.id for r in applicable_rules(_minimal_ctx(version=170000))]


def test_broken_rule_is_reported_not_silently_passed(monkeypatch, caplog):
    def boom(ctx):
        raise ZeroDivisionError("division by zero")

    broken = Rule(
        id="X99", title="Broken", pillar="SAFETY", severity="CRITICAL",
        applies_to="GLOBAL", pg_min=0, pg_max=0,
        condition=boom, message=lambda c: "", fix=lambda c: None, source="test",
    )
    import pg_autovacuum_advisor.rules as engine
    monkeypatch.setattr(engine, "ALL_RULES", [broken] + engine.ALL_RULES)

    errors = []
    findings = evaluate_rules(_minimal_ctx(), errors=errors)
    assert [e.rule_id for e in errors] == ["X99"]
    assert "ZeroDivisionError" in errors[0].error
    assert "X99" in caplog.text
    # other rules still evaluated
    assert any(f.rule.id == "G15" for f in findings)


def test_broken_table_rule_records_table(monkeypatch):
    broken = Rule(
        id="X98", title="Broken", pillar="SAFETY", severity="WARNING",
        applies_to="TABLE", pg_min=0, pg_max=0,
        condition=lambda ctx, t: 1 / 0, message=lambda c, t: "", fix=lambda c, t: None,
        source="test",
    )
    import pg_autovacuum_advisor.rules as engine
    monkeypatch.setattr(engine, "ALL_RULES", [broken])
    ctx = _minimal_ctx()
    ctx.tables = [TableStats("s", "t", 1, 0, None, 0, None, None, None, None, 0, 0, 0, 0)]
    errors = []
    evaluate_rules(ctx, errors=errors)
    assert errors[0].table == ("s", "t")
