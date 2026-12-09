# Contributing to pg_autovacuum_advisor

## Adding a New Rule

Each rule is ~10 lines of Python. Here's the template:

```python
Rule(
    id="G99",                              # Gxx=global, Txx=table, Bxx=blocker
    title="Short Descriptive Title",
    pillar="THROTTLING",                   # WORKERS|FREQUENCY|THROTTLING|MEMORY|BLOCKERS|SAFETY
    severity="WARNING",                    # CRITICAL|WARNING|INFO
    applies_to="GLOBAL",                   # GLOBAL or TABLE
    pg_min=130000,                         # 0 = no lower bound
    pg_max=0,                              # 0 = no upper bound
    condition=lambda ctx: (                # Boolean: should this rule fire?
        ctx.guc_int("some_param", 0) > threshold
    ),
    message=lambda ctx: (                  # Human-readable explanation
        f"The parameter is {ctx.guc_int('some_param', 0)}, which is too high."
    ),
    fix=lambda ctx: (                      # SQL fix, or None
        "ALTER SYSTEM SET some_param = better_value;\nSELECT pg_reload_conf();"
    ),
    source="https://postgresql.org/docs/... OR 'community heuristic - Name (Org)'",
    caveats="Optional: when this advice might not apply",
)
```

For **table-level** rules, condition/message/fix take `(ctx, t)` where `t` is a `TableStats` object:

```python
Rule(
    ...
    applies_to="TABLE",
    condition=lambda ctx, t: t.n_dead_tup > 100000,
    message=lambda ctx, t: f"Table {t.schema}.{t.name} has {t.n_dead_tup:,} dead tuples.",
    fix=lambda ctx, t: f"VACUUM ANALYZE {t.schema}.{t.name};",
)
```

### Where to put it

| Pillar | File |
|--------|------|
| SAFETY | `src/pg_autovacuum_advisor/rules/safety.py` |
| WORKERS | `src/pg_autovacuum_advisor/rules/workers.py` |
| FREQUENCY | `src/pg_autovacuum_advisor/rules/frequency.py` |
| THROTTLING | `src/pg_autovacuum_advisor/rules/throttling.py` |
| MEMORY | `src/pg_autovacuum_advisor/rules/memory.py` |
| BLOCKERS | `src/pg_autovacuum_advisor/rules/blockers.py` |

Add the rule to the appropriate `*_RULES` list in that file.

### Source Requirements

Every rule MUST have one of:

1. A direct PostgreSQL documentation URL
2. An explicit "community heuristic" label with:
   - A URL to the specific publication (blog post, talk recording, or vendor doc)
   - Enough context to identify the claim being cited

**Never** cite "common knowledge" or "best practice" without a named source.

### Testing

Add a test in `tests/test_rules/test_<pillar>.py`:

```python
def test_g99_fires_when_expected():
    ctx = _minimal_ctx(some_param=make_guc("some_param", "bad_value"))
    findings = evaluate_rules(ctx)
    g99 = [f for f in findings if f.rule.id == "G99"]
    assert len(g99) == 1
    assert "expected text" in g99[0].message

def test_g99_does_not_fire_when_good():
    ctx = _minimal_ctx(some_param=make_guc("some_param", "good_value"))
    findings = evaluate_rules(ctx)
    g99 = [f for f in findings if f.rule.id == "G99"]
    assert len(g99) == 0
```

## When a New PG Major Version Ships

Follow this checklist:

### 1. Read the release notes

Focus on sections mentioning: autovacuum, vacuum, MVCC, bloat, freezing, visibility map.

### 2. For each changed GUC default

- Set `pg_max` on the existing "old default is bad" rule to `(new_version_num - 1)`
- Add a new rule with `pg_min = new_version_num` if the new default still needs attention
- Update the throughput calculation in `metrics.py` if cost formulas changed

### 3. For each new GUC

- Add it to the collection query in `collector.py` (with version guard)
- Add a rule with `pg_min = introducing_version`
- If it has a `-1 means inherit` pattern, add it to metrics computation

### 4. For each removed GUC

- Set `pg_max` on affected rules
- Add version guard in `collector.py` so the query doesn't fail

### 5. Update docs

- Update `README.md` rule catalogue table
- Update `SPEC.md` version ranges
- Add a changelog entry

### 6. Add test cases

- Add a fixture for the new version's defaults in `tests/conftest.py`
- Test that version-gated rules fire/don't fire appropriately

## Development Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run tests
pytest tests/ -v

# Lint
ruff check src/ tests/

# Type check (optional)
# pip install mypy
# mypy src/
```

## Code Style

- Python 3.10+ (use `from __future__ import annotations` for modern syntax)
- Format with ruff
- No comments unless the WHY is non-obvious
- Rules are data, not code - keep them declarative

## Testing Against Real Databases

For integration testing against actual PostgreSQL instances:

```bash
# Start a test database
docker run -d --name pg-test -e POSTGRES_PASSWORD=test -p 5433:5432 postgres:16

# Run the advisor
pg-av-advisor -H localhost -p 5433 -d postgres -U postgres

# Cleanup
docker rm -f pg-test
```

Test against multiple versions:

```bash
for ver in 12 13 14 15 16 17; do
  docker run -d --name pg-$ver -e POSTGRES_PASSWORD=test -p $((5430+ver)):5432 postgres:$ver
  pg-av-advisor -H localhost -p $((5430+ver)) -d postgres -U postgres --json-file report-pg$ver.json
  docker rm -f pg-$ver
done
```
