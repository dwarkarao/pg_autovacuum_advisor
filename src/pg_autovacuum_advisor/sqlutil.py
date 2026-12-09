"""SQL text helpers for generated fixes.

Generated fixes are written to fixes.sql for a human to review and run, so
identifiers must be quoted exactly as PostgreSQL's quote_ident() would: a
table named ``Orders`` or ``my table`` (or one containing a double quote)
must not turn into SQL that targets a different object or fails to parse.
"""
from __future__ import annotations

import re

# Unquoted identifiers that never need quoting: lower-case start, then
# lower-case letters, digits, underscores or dollar signs.
_SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_$]*$")

# Reserved keywords that are never valid as bare identifiers. Not exhaustive
# for every context, but quoting a non-reserved word is always harmless.
_RESERVED = frozenset(["all", "analyse", "analyze", "and", "any", "array", "as", "asc", "asymmetric", "authorization", "binary", "both", "case", "cast", "check", "collate", "collation", "column", "concurrently", "constraint", "create", "cross", "current_catalog", "current_date", "current_role", "current_schema", "current_time", "current_timestamp", "current_user", "default", "deferrable", "desc", "distinct", "do", "else", "end", "except", "false", "fetch", "for", "foreign", "freeze", "from", "full", "grant", "group", "having", "ilike", "in", "initially", "inner", "intersect", "into", "is", "isnull", "join", "lateral", "leading", "left", "like", "limit", "localtime", "localtimestamp", "natural", "not", "notnull", "null", "offset", "on", "only", "or", "order", "outer", "overlaps", "placing", "primary", "references", "returning", "right", "select", "session_user", "similar", "some", "symmetric", "system_user", "table", "tablesample", "then", "to", "trailing", "true", "union", "unique", "user", "using", "variadic", "verbose", "when", "where", "window", "with"])


def quote_ident(name: str) -> str:
    """Quote an identifier the way PostgreSQL's quote_ident() does."""
    if _SAFE_IDENT.match(name) and name not in _RESERVED:
        return name
    return '"' + name.replace('"', '""') + '"'


def qualified(schema: str, name: str) -> str:
    """Schema-qualified, safely quoted relation name."""
    return f"{quote_ident(schema)}.{quote_ident(name)}"


def quote_literal(value: str) -> str:
    """Quote a string literal (standard_conforming_strings=on semantics)."""
    return "'" + value.replace("'", "''") + "'"
