# Changelog

## 0.2.0 (unreleased)

Production-readiness release. Validated live against RDS PostgreSQL 14-18,
Aurora PostgreSQL 18 and self-hosted PostgreSQL 14-19 (see TEST-RESULTS.md).

### Safety and robustness

- Session is opened with `default_transaction_read_only=on`, `statement_timeout`
  (default 30s, `--statement-timeout`), `lock_timeout=5s` and
  `application_name=pg_autovacuum_advisor`; `--connect-timeout` (default 10s).
- New `--sslmode`; host/port/dbname/user now fall back to libpq `PG*`
  environment variables and `~/.pgpass` instead of hard-coded defaults.
- Connection parameters are passed as keyword arguments, fixing failures with
  passwords containing spaces or quotes.
- A rule that raises is no longer silently treated as "passed": it is logged,
  listed in a new DATA QUALITY report section, and returned in JSON
  (`data_quality.rule_errors`).
- Collection gaps, a missing `pg_monitor` grant, and statistics reset within
  the last 24 hours are reported as data-quality warnings.
- New exit code 3 for "could not run" (usage errors, connection or collection
  failures, unwritable output). Previously usage errors exited 2, which CI
  read as "critical findings". Ctrl-C exits 130.

### Correctness

- Generated fixes quote identifiers (`quote_ident()` semantics): mixed-case or
  unusual table names previously produced SQL targeting the wrong object.
- T14 matched running vacuums by substring (`hot_dml` matched
  `tuned_hot_dml`) and considered vacuums in other databases; it now matches
  schema + table exactly within the current database.
- xmin-blocker analysis excludes the advisor's own session.
- T05 no longer claims the database "WILL enter read-only mode" at 90% of
  `autovacuum_freeze_max_age`; it states the real distance to the XID stop
  limit and reserves "EMERGENCY" for ages past the default failsafe (1.6B).
- G02 caveat is accurate for PG18+ (`autovacuum_max_workers` is reloadable up
  to `autovacuum_worker_slots`).
- "Rules evaluated" now counts rules applicable to the server version.
- Fixed a broken source link on G10.

### Packaging, tests and CI

- **Breaking:** requires Python 3.10+. Python 3.9 reached end-of-life in
  October 2025 and is no longer available on GitHub's current runners.

- JSON report adds `metadata.schema_version` (2) and `data_quality`.
- Version is single-sourced; full PyPI metadata; `py.typed`.
- Unit tests for every pillar, the engine, formatters, platform adaptation,
  identifier quoting and the CLI; live integration tests (`tests/integration`).
- GitHub Actions: ruff, unit tests on Python 3.10-3.14, integration tests
  against PostgreSQL 14-19 containers, and a build + `twine check` job.

## 0.1.0 (2026-06-10)

Initial release.

### Features

- 36 rules across 5 pillars: Workers, Frequency, Throttling, Memory, Blockers
- Version-gated rules (PostgreSQL 11-18)
- Auto-detects RDS/Aurora, adapts fix output to Parameter Group guidance
- Derived metrics: effective throughput, per-worker cost budget, max AV memory
- 3 output formats: terminal report, JSON, fixes.sql
- Exit codes for CI/CD integration (0=clean, 1=warning, 2=critical)
- `--dry-run` mode to inspect queries without connecting
- `--list-rules` to show full rule catalogue
- Pillar and severity filtering
- Every recommendation cites its source (PG docs or named community heuristic)
