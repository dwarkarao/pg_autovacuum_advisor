import pytest

from pg_autovacuum_advisor.context import TableStats, WraparoundInfo
from pg_autovacuum_advisor.rules import evaluate_rules
from pg_autovacuum_advisor.sqlutil import qualified, quote_ident, quote_literal
from tests.test_rules.test_safety import _minimal_ctx


@pytest.mark.parametrize("name,expected", [
    ("orders", "orders"),
    ("order_items2", "order_items2"),
    ("_x$y", "_x$y"),
    ("Orders", '"Orders"'),
    ("my table", '"my table"'),
    ('we"ird', '"we""ird"'),
    ("1abc", '"1abc"'),
    ("user", '"user"'),     # reserved keyword
    ("select", '"select"'),
    ("café", '"café"'),
])
def test_quote_ident(name, expected):
    assert quote_ident(name) == expected


def test_qualified_and_literal():
    assert qualified("Sales", "o'rders") == '"Sales"."o\'rders"'
    assert quote_literal('"Sales"."o\'rders"') == "'\"Sales\".\"o''rders\"'"


def test_fixes_quote_identifiers():
    """A mixed-case table name must produce SQL that targets that exact table."""
    ctx = _minimal_ctx()
    ctx.tables = [TableStats("App", "Order Items", 1_000_000, 1000, 0, 0,
                             None, None, None, None, 1, 1, 0, 0)]
    ctx.wraparound = [WraparoundInfo("App", "Order Items", 190_000_000, 0, 1_000_000, 1)]
    t05 = next(f for f in evaluate_rules(ctx) if f.rule.id == "T05")
    assert t05.fix_sql == 'VACUUM FREEZE "App"."Order Items";'
