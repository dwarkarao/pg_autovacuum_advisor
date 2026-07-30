# Changelog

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
