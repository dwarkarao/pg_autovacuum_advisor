from __future__ import annotations

from ..context import Context
from .models import Finding, Rule
from .safety import SAFETY_RULES
from .workers import WORKER_RULES
from .frequency import FREQUENCY_RULES
from .throttling import THROTTLING_RULES
from .memory import MEMORY_RULES
from .blockers import BLOCKER_RULES

ALL_RULES: list[Rule] = (
    SAFETY_RULES + BLOCKER_RULES + WORKER_RULES + THROTTLING_RULES + FREQUENCY_RULES + MEMORY_RULES
)


def evaluate_rules(ctx: Context, skip_rules: set[str] | None = None) -> list[Finding]:
    """Evaluate all applicable rules against the context and return findings."""
    skip = skip_rules or set()
    findings: list[Finding] = []

    for rule in ALL_RULES:
        if rule.id in skip:
            continue
        if not _version_applies(rule, ctx.version_num):
            continue

        if rule.applies_to == "GLOBAL":
            _evaluate_global_rule(rule, ctx, findings)
        elif rule.applies_to == "TABLE":
            _evaluate_table_rule(rule, ctx, findings)

    return findings


def _version_applies(rule: Rule, version_num: int) -> bool:
    if rule.pg_min and version_num < rule.pg_min:
        return False
    if rule.pg_max and version_num > rule.pg_max:
        return False
    return True


def _evaluate_global_rule(rule: Rule, ctx: Context, findings: list[Finding]) -> None:
    try:
        if rule.condition(ctx):
            msg = rule.message(ctx)
            fix = rule.fix(ctx)
            findings.append(Finding(
                rule=rule,
                message=msg,
                fix_sql=fix,
            ))
    except Exception:
        pass


def _evaluate_table_rule(rule: Rule, ctx: Context, findings: list[Finding]) -> None:
    for table in ctx.tables:
        try:
            if rule.condition(ctx, table):
                msg = rule.message(ctx, table)
                fix = rule.fix(ctx, table)
                findings.append(Finding(
                    rule=rule,
                    message=msg,
                    fix_sql=fix,
                    table=(table.schema, table.name),
                ))
        except Exception:
            pass
