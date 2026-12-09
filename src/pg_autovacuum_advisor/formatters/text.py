from __future__ import annotations

from datetime import datetime, timezone

from ..context import Context
from ..rules.models import Finding, RuleError


def format_text_report(
    ctx: Context,
    findings: list[Finding],
    rule_errors: list[RuleError] | None = None,
    rules_evaluated: int | None = None,
) -> str:
    """Format findings as a terminal-friendly text report."""
    lines: list[str] = []

    # Header
    lines.append("=" * 70)
    lines.append("  pg_autovacuum_advisor - Report")
    lines.append(f"  Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
    lines.append(f"  PostgreSQL: {ctx.version_string} (version_num: {ctx.version_num})")
    lines.append(f"  Platform:   {ctx.platform}")
    lines.append("=" * 70)
    lines.append("")

    # Summary
    critical = [f for f in findings if f.rule.severity == "CRITICAL"]
    warnings = [f for f in findings if f.rule.severity == "WARNING"]
    infos = [f for f in findings if f.rule.severity == "INFO"]

    from ..rules import applicable_rules

    if rules_evaluated is None:
        rules_evaluated = len(applicable_rules(ctx))
    rule_errors = rule_errors or []

    lines.append("-- SUMMARY " + "-" * 58)
    lines.append(f"  Tables scanned:    {ctx.table_count}")
    lines.append(f"  Rules evaluated:   {rules_evaluated}")
    lines.append(
        f"  Findings:          {len(critical)} CRITICAL, "
        f"{len(warnings)} WARNING, {len(infos)} INFO"
    )
    lines.append("")

    # Derived metrics
    throughput_str = (
        f"{ctx.read_throughput_mb_s:.0f} MB/s"
        if ctx.read_throughput_mb_s > 0
        else "unthrottled (no delay)"
    )
    lines.append(f"  Effective AV read throughput:  {throughput_str}")
    lines.append(f"  Per-worker cost budget:       {ctx.per_worker_budget:.0f} (of {ctx.effective_cost_limit} total)")
    lines.append(f"  Max potential AV memory:      {ctx.max_av_memory_mb} MB")
    if ctx.xmin_horizon_age is not None:
        lines.append(f"  xmin horizon age:             {ctx.xmin_horizon_age:,} transactions")
    lines.append("=" * 70)
    lines.append("")

    # Data quality: anything that makes this report incomplete
    if ctx.collection_warnings or rule_errors:
        lines.append("-- DATA QUALITY " + "-" * 53)
        lines.append("  This report may be incomplete:")
        for w in ctx.collection_warnings:
            lines.append(f"  ! {w}")
        for e in rule_errors:
            where = f" on {e.table[0]}.{e.table[1]}" if e.table else ""
            lines.append(f"  ! Rule {e.rule_id} could not be evaluated{where}: {e.error}")
        lines.append("")

    # Findings by severity
    if critical:
        lines.append("-- CRITICAL " + "-" * 57)
        lines.append("")
        for f in critical:
            _format_finding(f, lines)

    if warnings:
        lines.append("-- WARNING " + "-" * 58)
        lines.append("")
        for f in warnings:
            _format_finding(f, lines)

    if infos:
        lines.append("-- INFO " + "-" * 61)
        lines.append("")
        for f in infos:
            _format_finding(f, lines)

    # Clean areas
    all_pillars = {"WORKERS", "FREQUENCY", "THROTTLING", "MEMORY", "BLOCKERS", "SAFETY"}
    triggered_pillars = {f.rule.pillar for f in findings if f.rule.severity in ("CRITICAL", "WARNING")}
    clean_pillars = all_pillars - triggered_pillars
    if clean_pillars:
        lines.append("-- CLEAN " + "-" * 60)
        for p in sorted(clean_pillars):
            lines.append(f"  No CRITICAL/WARNING findings in: {p}")
        lines.append("")

    lines.append("=" * 70)
    return "\n".join(lines)


def _format_finding(f: Finding, lines: list[str]) -> None:
    table_str = f"  ({f.table[0]}.{f.table[1]})" if f.table else ""
    lines.append(f"[{f.rule.severity}/{f.rule.pillar}] {f.rule.id}: {f.rule.title}{table_str}")
    lines.append(f"  {f.message}")
    lines.append(f"  Source: {f.rule.source}")
    if f.rule.caveats:
        lines.append(f"  Caveat: {f.rule.caveats}")
    if f.platform_note:
        lines.append(f"  Platform: {f.platform_note}")
    if f.fix_sql:
        lines.append("  Fix:")
        for fix_line in f.fix_sql.strip().split("\n"):
            lines.append(f"    {fix_line}")
    else:
        lines.append("  Fix: No automated fix - see message")
    lines.append("")
