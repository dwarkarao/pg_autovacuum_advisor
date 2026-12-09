from __future__ import annotations

import json
from datetime import datetime, timezone

from ..context import Context
from ..rules.models import Finding, RuleError

JSON_SCHEMA_VERSION = 2


def format_json_report(
    ctx: Context,
    findings: list[Finding],
    rule_errors: list[RuleError] | None = None,
    rules_evaluated: int | None = None,
) -> str:
    """Format findings as a JSON report."""
    from .. import __version__
    from ..rules import applicable_rules

    if rules_evaluated is None:
        rules_evaluated = len(applicable_rules(ctx))

    report = {
        "metadata": {
            "schema_version": JSON_SCHEMA_VERSION,
            "tool_version": __version__,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "pg_version_num": ctx.version_num,
            "pg_version_string": ctx.version_string,
            "platform": ctx.platform,
            "tables_scanned": ctx.table_count,
            "rules_evaluated": rules_evaluated,
            "has_monitor_privileges": ctx.has_monitor_privileges,
            "stats_reset": ctx.stats_reset,
            "pg_stat_statements": ctx.pgss_installed,
        },
        "data_quality": {
            "complete": not (ctx.collection_warnings or rule_errors),
            "collection_warnings": list(ctx.collection_warnings),
            "rule_errors": [
                {
                    "rule_id": e.rule_id,
                    "table": {"schema": e.table[0], "name": e.table[1]} if e.table else None,
                    "error": e.error,
                }
                for e in (rule_errors or [])
            ],
        },
        "derived_metrics": {
            "effective_cost_limit": ctx.effective_cost_limit,
            "effective_cost_delay_ms": ctx.effective_cost_delay_ms,
            "per_worker_budget": round(ctx.per_worker_budget, 1),
            "read_throughput_mb_s": round(ctx.read_throughput_mb_s, 1),
            "write_throughput_mb_s": round(ctx.write_throughput_mb_s, 1),
            "effective_work_mem_mb": ctx.effective_work_mem_mb,
            "max_av_memory_mb": ctx.max_av_memory_mb,
            "xmin_horizon_age": ctx.xmin_horizon_age,
            "total_table_bytes": ctx.total_table_bytes,
        },
        "summary": {
            "critical": sum(1 for f in findings if f.rule.severity == "CRITICAL"),
            "warning": sum(1 for f in findings if f.rule.severity == "WARNING"),
            "info": sum(1 for f in findings if f.rule.severity == "INFO"),
        },
        "findings": [_finding_to_dict(f) for f in findings],
    }
    return json.dumps(report, indent=2, default=str)


def _finding_to_dict(f: Finding) -> dict:
    result = {
        "id": f.rule.id,
        "title": f.rule.title,
        "pillar": f.rule.pillar,
        "severity": f.rule.severity,
        "applies_to": f.rule.applies_to,
        "message": f.message,
        "source": f.rule.source,
        "fix_sql": f.fix_sql,
        "caveats": f.rule.caveats,
        "platform_note": f.platform_note,
    }
    if f.table:
        result["table"] = {"schema": f.table[0], "name": f.table[1]}
    return result
