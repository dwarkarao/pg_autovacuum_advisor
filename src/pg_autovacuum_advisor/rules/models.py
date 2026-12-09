from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Rule:
    id: str
    title: str
    pillar: str  # WORKERS|FREQUENCY|THROTTLING|MEMORY|BLOCKERS|SAFETY
    severity: str  # CRITICAL|WARNING|INFO
    applies_to: str  # GLOBAL|TABLE
    pg_min: int  # 0 = no lower bound
    pg_max: int  # 0 = no upper bound
    condition: Callable[[Any], bool]
    message: Callable[[Any], str]
    fix: Callable[[Any], str | None]
    source: str
    caveats: str | None = None


@dataclass
class Finding:
    rule: Rule
    message: str
    fix_sql: str | None
    platform_note: str | None = None
    table: tuple[str, str] | None = None  # (schema, name)
    context_values: dict = field(default_factory=dict)


@dataclass
class RuleError:
    """A rule that raised during evaluation (reported, never silently dropped)."""
    rule_id: str
    error: str
    table: tuple[str, str] | None = None
