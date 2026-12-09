import json

from pg_autovacuum_advisor.formatters import (
    format_json_report,
    format_sql_fixes,
    format_text_report,
)
from pg_autovacuum_advisor.rules import evaluate_rules
from pg_autovacuum_advisor.rules.models import RuleError


def test_text_report_sections(pg16_default_ctx):
    findings = evaluate_rules(pg16_default_ctx)
    out = format_text_report(pg16_default_ctx, findings)
    assert "-- SUMMARY" in out
    assert "PostgreSQL: 16.4" in out
    assert "DATA QUALITY" not in out  # complete run


def test_text_report_shows_data_quality(pg16_default_ctx):
    pg16_default_ctx.collection_warnings.append("Could not collect xmin blockers: x")
    errs = [RuleError(rule_id="T06", error="KeyError: 'x'", table=("public", "orders"))]
    out = format_text_report(pg16_default_ctx, [], errs)
    assert "DATA QUALITY" in out
    assert "Could not collect xmin blockers" in out
    assert "Rule T06 could not be evaluated on public.orders" in out


def test_json_report_schema(pg16_default_ctx):
    findings = evaluate_rules(pg16_default_ctx)
    doc = json.loads(format_json_report(pg16_default_ctx, findings, [], 30))
    assert doc["metadata"]["schema_version"] == 2
    assert doc["metadata"]["rules_evaluated"] == 30
    assert doc["data_quality"] == {"complete": True, "collection_warnings": [], "rule_errors": []}
    assert doc["summary"]["critical"] + doc["summary"]["warning"] + doc["summary"]["info"] == len(findings)
    for f in doc["findings"]:
        assert {"id", "title", "pillar", "severity", "message", "source"} <= f.keys()


def test_json_report_incomplete(pg16_default_ctx):
    errs = [RuleError(rule_id="G02", error="boom")]
    doc = json.loads(format_json_report(pg16_default_ctx, [], errs))
    assert doc["data_quality"]["complete"] is False
    assert doc["data_quality"]["rule_errors"][0] == {"rule_id": "G02", "table": None, "error": "boom"}


def test_sql_fixes_excludes_info_and_terminates_statements(pg16_default_ctx):
    findings = evaluate_rules(pg16_default_ctx)
    sql = format_sql_fixes(pg16_default_ctx, findings)
    assert "REVIEW BEFORE RUNNING" in sql
    body = [ln for ln in sql.splitlines() if ln and not ln.startswith("--")]
    assert body, "expected at least one fix for the PG16 default context"
    assert all(ln.endswith(";") or ln.startswith("SELECT") for ln in body)
    info_ids = {f.rule.id for f in findings if f.rule.severity == "INFO"}
    for rid in info_ids:
        assert f"] {rid}:" not in sql
