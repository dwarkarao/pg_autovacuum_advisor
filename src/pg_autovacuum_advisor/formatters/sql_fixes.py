from __future__ import annotations

from datetime import datetime, timezone

from ..context import Context
from ..rules.models import Finding


def format_sql_fixes(ctx: Context, findings: list[Finding]) -> str:
    """Generate a fixes.sql file from findings that have actionable fixes."""
    lines: list[str] = []

    lines.append("-- pg_autovacuum_advisor - Generated Fixes")
    lines.append(
        f"-- Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"
    )
    lines.append(f"-- Database:  {ctx.version_string} | Platform: {ctx.platform}")
    lines.append("--")
    lines.append("-- REVIEW BEFORE RUNNING. Not all fixes suit all workloads.")
    lines.append("-- Fixes are ordered: CRITICAL first, then WARNING.")
    lines.append("-- INFO-only findings do not generate fixes.")
    lines.append("-- Rules with no automated fix do not appear here.")
    lines.append("--")
    lines.append("-- This file is idempotent - safe to run multiple times.")
    lines.append("-" * 70)
    lines.append("")

    # Filter to findings with fixes, exclude INFO
    fixable = [
        f
        for f in findings
        if f.fix_sql is not None and f.rule.severity in ("CRITICAL", "WARNING")
    ]

    if not fixable:
        lines.append("-- No actionable fixes generated. All clear!")
        return "\n".join(lines)

    # Group by severity
    critical_fixes = [f for f in fixable if f.rule.severity == "CRITICAL"]
    warning_fixes = [f for f in fixable if f.rule.severity == "WARNING"]

    if critical_fixes:
        lines.append("-- === CRITICAL FIXES ===")
        lines.append("")
        for f in critical_fixes:
            _write_fix_block(f, lines)

    if warning_fixes:
        lines.append("-- === WARNING FIXES ===")
        lines.append("")
        for f in warning_fixes:
            _write_fix_block(f, lines)

    return "\n".join(lines)


def _write_fix_block(f: Finding, lines: list[str]) -> None:
    table_str = f" - {f.table[0]}.{f.table[1]}" if f.table else ""
    lines.append(f"-- [{f.rule.severity}] {f.rule.id}: {f.rule.title}{table_str}")
    lines.append(f"-- {f.message[:120]}")
    if f.platform_note:
        lines.append(f"-- PLATFORM NOTE: {f.platform_note}")
    if f.rule.caveats:
        lines.append(f"-- CAVEAT: {f.rule.caveats}")
    lines.append(f.fix_sql.rstrip(";") + ";")
    lines.append("")
