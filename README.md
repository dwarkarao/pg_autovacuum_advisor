# pg_autovacuum_advisor

A static, read-only PostgreSQL autovacuum configuration advisor. Connects to any PostgreSQL database (self-hosted, RDS, or Aurora), evaluates 36 rules across 5 tuning pillars, and produces actionable findings with ready-to-run SQL fixes.

## Why This Exists

> "Every single client which comes to us, we talk about autovacuum tuning... in 100% of cases there is something that should be done there."
> — Nikolay Samokhvalov, postgres.fm

Autovacuum defaults are calibrated for tiny databases. A 10TB cluster with 3 workers and `cost_limit=200` is running garbage collection through a straw. This tool detects these misconfigurations before they become incidents.

## What It Does

```
┌─────────────────────────────────────────────────┐
│  Connect (read-only, pg_monitor role)           │
│  ↓                                              │
│  Collect (14 SQL queries, version-aware)        │
│  ↓                                              │
│  Compute derived metrics (throughput, budgets)  │
│  ↓                                              │
│  Evaluate 36 rules (version-gated, cited)       │
│  ↓                                              │
│  Output: report + fixes.sql + JSON              │
└─────────────────────────────────────────────────┘
```

**Zero writes. Zero risk. Works on RDS/Aurora.**

## The 5 Pillars

| Pillar | What It Checks | Example Finding |
|--------|---------------|-----------------|
| **Workers** | Parallelism of vacuum | "3 workers for 200 tables — they can't keep up" |
| **Frequency** | How often vacuum visits tables | "scale_factor=0.2 on a 50M-row table = 10M dead tuples before cleanup" |
| **Throttling** | I/O budget per unit time | "Effective throughput: 78 MB/s for 500GB of data" |
| **Memory** | Per-worker memory budget | "PG17 removed the 1GB cap — you're inheriting 4GB × 8 workers" |
| **Blockers** | xmin horizon problems | "Idle-in-transaction session holding back vacuum for 2 hours" |

## Quick Start

### Installation

```bash
pip install pg-autovacuum-advisor
```

Or from source:

```bash
git clone https://github.com/yourorg/pg-autovacuum-advisor.git
cd pg-autovacuum-advisor
pip install -e .
```

### Usage

```bash
# Basic — connect and report
pg-av-advisor -H localhost -d mydb -U postgres

# RDS/Aurora (auto-detected, fixes adapted to Parameter Groups)
pg-av-advisor -H mydb.cluster-xyz.us-east-1.rds.amazonaws.com \
              -d mydb -U monitor_user --password

# Connection string
pg-av-advisor --connection-string "postgresql://user:pass@host:5432/db?sslmode=require"

# JSON output for CI/CD
pg-av-advisor -d mydb --json --json-file report.json

# Filter by pillar
pg-av-advisor -d mydb --pillar throttling --pillar memory

# Only critical and warning (skip info)
pg-av-advisor -d mydb -q

# Show all queries without connecting
pg-av-advisor --dry-run

# List all rules
pg-av-advisor --list-rules
```

### Required Permissions

```sql
-- Minimum: pg_monitor role (no superuser needed)
GRANT pg_monitor TO your_monitoring_user;
```

On RDS/Aurora, `rds_superuser` already has the necessary access.

## Example Output

```
======================================================================
  pg_autovacuum_advisor — Report
  PostgreSQL: 16.4 (version_num: 160000)
  Platform:   rds
======================================================================

── SUMMARY ──────────────────────────────────────────────────────────
  Tables scanned:    142
  Findings:          2 CRITICAL, 8 WARNING, 3 INFO

  Effective AV read throughput:  78 MB/s
  Per-worker cost budget:       67 (of 200 total)
  Max potential AV memory:      192 MB
  xmin horizon age:             2,340,000 transactions
======================================================================

── CRITICAL ─────────────────────────────────────────────────────────

[CRITICAL/BLOCKERS] B02: xmin Horizon — Idle in Transaction
  Session PID 12345 is idle in transaction for 95 minutes, holding xmin
  back by 2,340,000 transactions. This blocks vacuum across ALL tables.
  Source: https://www.postgresql.org/docs/current/runtime-config-client.html
  Platform: RDS/Aurora: Set in Parameter Group:
    idle_in_transaction_session_timeout = 5min
  Fix: No automated fix — see message

── WARNING ──────────────────────────────────────────────────────────

[WARNING/THROTTLING] G11: Cost Limit Default Low
  Effective cost_limit=200. Combined with 3 workers, each gets ~67
  cost/cycle. Estimated throughput: 78 MB/s. For 450GB of data,
  raising to 1000-2000 is recommended.
  Source: community heuristic — Christophe Pettus (PGExperts)
  Platform: RDS/Aurora: Set in Parameter Group:
    autovacuum_vacuum_cost_limit = 1000

[WARNING/FREQUENCY] T01: Vacuum Scale Factor High (public.orders)
  Table public.orders has 50,000,000 rows with scale_factor=0.2.
  Vacuum won't trigger until ~10,000,000 dead tuples accumulate.
  Source: community heuristic — Tomas Vondra (EDB), Nikolay Samokhvalov
  Fix:
    ALTER TABLE public.orders SET (autovacuum_vacuum_scale_factor = 0.01);
```

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | No critical or warning findings |
| 1 | Warning-level findings present |
| 2 | Critical findings present |

Use in CI/CD pipelines:

```bash
pg-av-advisor -d mydb -q || echo "Autovacuum configuration needs attention"
```

## Rule Catalogue

36 rules, all version-gated (PG11–PG18):

| ID | Pillar | Severity | Title | PG Range |
|----|--------|----------|-------|----------|
| G01 | SAFETY | CRITICAL | Autovacuum Disabled | all |
| G02 | WORKERS | WARNING | Workers Low for Workload | all |
| G03 | WORKERS | WARNING | Workers High Without Cost Limit | all |
| G04 | FREQUENCY | WARNING | Naptime High — Many Databases | all |
| G05 | FREQUENCY | INFO | Naptime Default — High Churn | all |
| G06 | FREQUENCY | INFO | Insert Vacuum Not Applicable | <13 |
| G07 | FREQUENCY | WARNING | Insert Threshold — Large Tables | 13+ |
| G08 | FREQUENCY | INFO | Max Threshold Missing | <18 |
| G09 | THROTTLING | WARNING | Cost Delay High (Pre-PG12) | <12 |
| G10 | THROTTLING | WARNING | Cost Delay Zero — Write Storm | all |
| G11 | THROTTLING | WARNING | Cost Limit Default Low | all |
| G12 | THROTTLING | INFO | Cost Page Miss Old Default | <14 |
| G13 | THROTTLING | WARNING | Effective Throughput Low | all |
| G14 | MEMORY | WARNING | Work Mem Inherited (PG17+) | 17+ |
| G15 | MEMORY | INFO | Work Mem Inherited — Coupling | all |
| G16 | SAFETY | INFO | Failsafe Not Available | <14 |
| G17 | SAFETY | CRITICAL | Track Counts Disabled | all |
| G18 | THROTTLING | INFO | Buffer Usage Limit Low | 16+ |
| B01 | BLOCKERS | CRITICAL | xmin — Long Transaction | all |
| B02 | BLOCKERS | CRITICAL | xmin — Idle in Transaction | all |
| B03 | BLOCKERS | CRITICAL | xmin — Orphaned Prepared Txn | all |
| B04 | BLOCKERS | CRITICAL | xmin — Stale Replication Slot | all |
| T01 | FREQUENCY | WARNING | Vacuum Scale Factor High | all |
| T02 | FREQUENCY | WARNING | Analyze Scale Factor High | all |
| T03 | FREQUENCY | WARNING | Insert Scale Factor High | 13+ |
| T04 | SAFETY | CRITICAL | Wraparound Danger | all |
| T05 | SAFETY | CRITICAL | Wraparound Emergency | all |
| T06 | FREQUENCY | CRITICAL | High Dead Tuple Ratio | all |
| T07 | FREQUENCY | WARNING | Never Vacuumed | all |
| T08 | FREQUENCY | WARNING | Stale Vacuum | all |
| T09 | FREQUENCY | WARNING | Stale Analyze | all |
| T10 | FREQUENCY | WARNING | Insert-Heavy Never Vacuumed | 13+ |
| T11 | SAFETY | WARNING | Per-Table Autovacuum Disabled | all |
| T12 | THROTTLING | INFO | Per-Table Cost Limit Exempt | all |
| T13 | SAFETY | INFO | Bloat Estimate Unreliable | all |
| T14 | THROTTLING | INFO | Long-Running Vacuum | all |

## Platform Support

| Platform | Status | Fix Format |
|----------|--------|-----------|
| Self-hosted | Full support | `ALTER SYSTEM SET ...` |
| AWS RDS | Full support | Parameter Group guidance |
| AWS Aurora | Full support | Parameter Group guidance |
| Per-table `ALTER TABLE` | Works everywhere | Direct SQL |

The tool auto-detects the platform and adapts its fix recommendations.

## Sources

Every recommendation cites its source. No "best practices" without attribution.

| Source | Attribution |
|--------|------------|
| [PG Docs](https://www.postgresql.org/docs/current/runtime-config-autovacuum.html) | PostgreSQL Global Development Group |
| [Autovacuum Tuning Basics](https://www.enterprisedb.com/blog/autovacuum-tuning-basics) | Tomas Vondra, EDB |
| [postgres.fm](https://postgres.fm/episodes/autovacuum-tuning) | Nikolay Samokhvalov & Michael Christofides |
| [thebuild.com](https://thebuild.com/blog) | Christophe Pettus, PGExperts |
| [Citus Blog](https://www.citusdata.com/blog/2016/11/04/autovacuum-not-the-enemy/) | Joe Nelson, Citus/Microsoft |
| [Cybertec Blog](https://www.cybertec-postgresql.com/en/autovacuum-monitoring/) | Laurenz Albe, Cybertec |
| [ardentperf.com](https://ardentperf.com/2026/04/12/zero-autovacuum-vacuum-cost-delay-write-storms-and-you/) | Jeremy Schneider |
| [pganalyze Blog](https://pganalyze.com/blog/visualizing-and-tuning-postgres-autovacuum) | Lukas Fittl, pganalyze |
| [Azure PG Docs](https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/how-to-autovacuum-tuning) | Microsoft |

## Development

```bash
# Clone and install in development mode
git clone https://github.com/yourorg/pg-autovacuum-advisor.git
cd pg-autovacuum-advisor
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run tests (no database needed)
pytest tests/ -v

# Lint
ruff check src/ tests/

# See what queries would run
pg-av-advisor --dry-run
```

## How It Works Internally

1. **Collector** (`collector.py`) — 14 read-only SQL queries, version-gated
2. **Metrics** (`metrics.py`) — Computes derived values (effective throughput, per-worker budget, max memory)
3. **Rules** (`rules/`) — 36 rules as data structures with lambda conditions
4. **Platform** (`platform.py`) — Detects RDS/Aurora, adapts fix output
5. **Formatters** (`formatters/`) — Text report, JSON, and SQL fixes

Adding a rule is ~10 lines of Python. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT
