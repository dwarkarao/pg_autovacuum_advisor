"""End-to-end tests against a live PostgreSQL loaded with the table zoo.

Skipped unless PGAV_IT_ADMIN_DSN points at a database the test may modify
(it creates the ``zoo`` schema and two roles). CI runs this against official
postgres:14..19 images; the 2026-12 live campaign ran the same scenario against
RDS 14-18, Aurora 18 and self-hosted 14-19 (see TEST-RESULTS.md).
"""
from __future__ import annotations

import json
import os
import pathlib

import pytest

psycopg = pytest.importorskip("psycopg")
from psycopg import sql  # noqa: E402

ADMIN_DSN = os.environ.get("PGAV_IT_ADMIN_DSN")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not ADMIN_DSN, reason="PGAV_IT_ADMIN_DSN not set"),
]

ROOT = pathlib.Path(__file__).resolve().parents[2]
MONITOR_PW = os.environ.get("PGAV_IT_MONITOR_PASSWORD", "it-monitor-pw")


@pytest.fixture(scope="module")
def zoo_db():
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        info = conn.info
        for role, monitor in (("av_monitor", True), ("av_noprivs", False)):
            conn.execute(f"DROP ROLE IF EXISTS {role}")
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(MONITOR_PW)
                )
            )
            if monitor:
                conn.execute(f"GRANT pg_monitor TO {role}")
        for script in ("scripts/table_zoo.sql", "scripts/zoo_extra.sql"):
            # One statement at a time: a multi-statement string is an implicit
            # transaction, and VACUUM refuses to run inside one.
            for stmt in _statements((ROOT / script).read_text()):
                conn.execute(stmt)
        yield {"host": info.host, "port": info.port, "dbname": info.dbname}


def _statements(script: str) -> list[str]:
    """Split a plain SQL script (no functions/DO blocks) into statements."""
    out = []
    for chunk in script.split(";\n"):
        body = "\n".join(ln for ln in chunk.splitlines() if not ln.lstrip().startswith("--")).strip()
        if body:
            out.append(body.rstrip(";"))
    return out


def _run(zoo_db, user, tmp_path, *extra):
    from pg_autovacuum_advisor import cli

    out = tmp_path / f"{user}.json"
    fixes = tmp_path / "fixes.sql"
    os.environ["PGPASSWORD"] = MONITOR_PW
    rc = cli.main([
        "-H", str(zoo_db["host"]), "-p", str(zoo_db["port"]), "-d", zoo_db["dbname"],
        "-U", user, "--json-file", str(out), "--fixes", str(fixes), "-o", str(tmp_path / "r.txt"),
        *extra,
    ])
    return rc, json.loads(out.read_text()), fixes.read_text() if fixes.exists() else ""


def _by_table(doc):
    res: dict[str, set[str]] = {}
    for f in doc["findings"]:
        if "table" in f:
            res.setdefault(f["table"]["name"], set()).add(f["id"])
    return res


def test_least_privilege_run(zoo_db, tmp_path):
    rc, doc, fixes = _run(zoo_db, "av_monitor", tmp_path)
    assert rc == 2  # T06 on heavy_bloat is CRITICAL
    assert doc["metadata"]["has_monitor_privileges"] is True
    assert doc["data_quality"]["rule_errors"] == []
    tables = _by_table(doc)

    # heavy_bloat: autovacuum disabled -> T06 + T11; T07/T10 suppressed (D2)
    assert {"T06", "T11"} <= tables["heavy_bloat"]
    assert not {"T07", "T10"} & tables["heavy_bloat"]
    # manual-vacuum-only table is not "never vacuumed" (D1)
    assert "T07" not in tables.get("cold_archive", set())
    # per-table tuned settings resolved: no T01/T02 (effective-value resolution)
    assert not {"T01", "T02"} & tables.get("tuned_hot_dml", set())
    # per-table cost override
    assert "T12" in tables["queue_pattern"]
    # tiny table never triggers anything
    assert "tiny_lookup" not in tables

    # mixed-case identifier is quoted in generated SQL
    assert 'ALTER TABLE zoo."Mixed Case" RESET (autovacuum_enabled);' in fixes


def test_without_pg_monitor_flags_incomplete(zoo_db, tmp_path):
    rc, doc, _ = _run(zoo_db, "av_noprivs", tmp_path, "--no-fixes")
    assert rc in (1, 2)
    assert doc["metadata"]["has_monitor_privileges"] is False
    assert doc["data_quality"]["complete"] is False
    assert any("pg_monitor" in w for w in doc["data_quality"]["collection_warnings"])


def test_session_is_read_only(zoo_db):
    from pg_autovacuum_advisor import cli

    args = cli.build_parser().parse_args([
        "-H", str(zoo_db["host"]), "-p", str(zoo_db["port"]), "-d", zoo_db["dbname"],
        "-U", "av_monitor",
    ])
    with psycopg.connect(autocommit=True, password=MONITOR_PW, **cli.connection_kwargs(args)) as c:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            c.execute("CREATE TEMP TABLE should_fail(i int)")
        assert c.execute("SHOW application_name").fetchone()[0] == "pg_autovacuum_advisor"


def test_generated_fixes_apply_cleanly(zoo_db, tmp_path):
    _, _, fixes = _run(zoo_db, "av_monitor", tmp_path)
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        for stmt in _statements(fixes):
            conn.execute(stmt)
        conn.execute("ANALYZE")
    _, doc, _ = _run(zoo_db, "av_monitor", tmp_path, "--no-fixes")
    tables = _by_table(doc)
    assert "T06" not in tables.get("heavy_bloat", set())
    assert "T11" not in tables.get("Mixed Case", set())
