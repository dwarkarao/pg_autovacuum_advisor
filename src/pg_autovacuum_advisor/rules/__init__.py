from __future__ import annotations

import logging

from ..context import Context
from .blockers import BLOCKER_RULES
from .frequency import FREQUENCY_RULES
from .memory import MEMORY_RULES
from .models import Finding, Rule, RuleError
from .safety import SAFETY_RULES
from .throttling import THROTTLING_RULES
from .workers import WORKER_RULES

logger = logging.getLogger(__name__)

ALL_RULES: list[Rule] = (
    SAFETY_RULES + BLOCKER_RULES + WORKER_RULES + THROTTLING_RULES + FREQUENCY_RULES + MEMORY_RULES
)


def evaluate_rules(
    ctx: Context,
    skip_rules: set[str] | None = None,
    errors: list[RuleError] | None = None,
) -> list[Finding]:
    """Evaluate all applicable rules against the context and return findings.

    A rule that raises is never allowed to abort the run, but it is also never
    silently treated as "passed": the failure is logged and, when ``errors`` is
    given, appended to it so callers can surface it in the report.
    """
    skip = skip_rules or set()
    findings: list[Finding] = []
    sink = errors if errors is not None else []

    for rule in ALL_RULES:
        if rule.id in skip:
            continue
        if not _version_applies(rule, ctx.version_num):
            continue

        if rule.applies_to == "GLOBAL":
            _evaluate_global_rule(rule, ctx, findings, sink)
        elif rule.applies_to == "TABLE":
            _evaluate_table_rule(rule, ctx, findings, sink)

    return findings


def applicable_rules(ctx: Context, skip_rules: set[str] | None = None) -> list[Rule]:
    """Rules that are version-applicable and not skipped for this context."""
    skip = skip_rules or set()
    return [r for r in ALL_RULES if r.id not in skip and _version_applies(r, ctx.version_num)]


def _version_applies(rule: Rule, version_num: int) -> bool:
    if rule.pg_min and version_num < rule.pg_min:
        return False
    if rule.pg_max and version_num > rule.pg_max:
        return False
    return True


def _record_error(rule: Rule, exc: Exception, sink: list[RuleError], table=None) -> None:
    where = f" on {table[0]}.{table[1]}" if table else ""
    logger.warning("Rule %s failed to evaluate%s: %s: %s", rule.id, where, type(exc).__name__, exc)
    logger.debug("Rule %s traceback", rule.id, exc_info=exc)
    sink.append(RuleError(rule_id=rule.id, table=table, error=f"{type(exc).__name__}: {exc}"))


def _evaluate_global_rule(
    rule: Rule, ctx: Context, findings: list[Finding], sink: list[RuleError]
) -> None:
    try:
        if rule.condition(ctx):
            findings.append(Finding(
                rule=rule,
                message=rule.message(ctx),
                fix_sql=rule.fix(ctx),
            ))
    except Exception as exc:  # noqa: BLE001 - a broken rule must not abort the run
        _record_error(rule, exc, sink)


def _evaluate_table_rule(
    rule: Rule, ctx: Context, findings: list[Finding], sink: list[RuleError]
) -> None:
    for table in ctx.tables:
        key = (table.schema, table.name)
        try:
            if rule.condition(ctx, table):
                findings.append(Finding(
                    rule=rule,
                    message=rule.message(ctx, table),
                    fix_sql=rule.fix(ctx, table),
                    table=key,
                ))
        except Exception as exc:  # noqa: BLE001
            _record_error(rule, exc, sink, table=key)
