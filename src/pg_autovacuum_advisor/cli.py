from __future__ import annotations

import argparse
import logging
import sys

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pg-av-advisor",
        description=(
            "pg_autovacuum_advisor — PostgreSQL autovacuum configuration advisor. "
            "Connects to a live database, evaluates 36 rules across 5 pillars "
            "(Workers, Frequency, Throttling, Memory, Blockers), and produces "
            "findings with ready-to-run SQL fixes."
        ),
    )

    # Connection
    conn_group = parser.add_argument_group("Connection")
    conn_group.add_argument("-H", "--host", default="localhost", help="Database host")
    conn_group.add_argument("-p", "--port", type=int, default=5432, help="Database port")
    conn_group.add_argument("-d", "--dbname", help="Database name (required unless --connection-string)")
    conn_group.add_argument("-U", "--user", help="Database user")
    conn_group.add_argument("--password", action="store_true", help="Prompt for password")
    conn_group.add_argument(
        "--connection-string", dest="conninfo",
        help="Full connection URI (postgresql://user:pass@host:port/db)"
    )

    # Output
    out_group = parser.add_argument_group("Output")
    out_group.add_argument("-o", "--output", help="Write text report to file (default: stdout)")
    out_group.add_argument("--fixes", default="fixes.sql", help="Write SQL fixes to file")
    out_group.add_argument("--no-fixes", action="store_true", help="Don't generate fixes.sql")
    out_group.add_argument("--json", action="store_true", help="Output JSON instead of text")
    out_group.add_argument("--json-file", help="Write JSON report to file")
    out_group.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    out_group.add_argument("-q", "--quiet", action="store_true", help="Only CRITICAL and WARNING")

    # Filtering
    filter_group = parser.add_argument_group("Filtering")
    filter_group.add_argument(
        "--pillar", action="append", dest="pillars",
        choices=["workers", "frequency", "throttling", "memory", "blockers", "safety"],
        help="Only evaluate rules for specific pillar (repeatable)"
    )
    filter_group.add_argument(
        "--severity", choices=["critical", "warning", "info"],
        help="Minimum severity to report"
    )
    filter_group.add_argument(
        "--skip-rule", action="append", dest="skip_rules", default=[],
        help="Skip specific rule ID (repeatable)"
    )

    # Options
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--list-rules", action="store_true", help="Show all rules and exit")
    parser.add_argument("--dry-run", action="store_true", help="Show queries without connecting")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )

    if args.list_rules:
        return _list_rules()

    if args.dry_run:
        return _dry_run()

    if not args.conninfo and not args.dbname:
        parser.error("Either --dbname or --connection-string is required")

    return _run_advisor(args)


def _list_rules() -> int:
    from .rules import ALL_RULES

    print(f"{'ID':<5} {'Pillar':<12} {'Severity':<9} {'Scope':<7} {'PG Range':<12} Title")
    print("-" * 80)
    for r in ALL_RULES:
        pg_range = ""
        if r.pg_min and r.pg_max:
            pg_range = f"{r.pg_min}-{r.pg_max}"
        elif r.pg_min:
            pg_range = f">={r.pg_min}"
        elif r.pg_max:
            pg_range = f"<={r.pg_max}"
        else:
            pg_range = "all"
        print(f"{r.id:<5} {r.pillar:<12} {r.severity:<9} {r.applies_to:<7} {pg_range:<12} {r.title}")
    return 0


def _dry_run() -> int:
    from .collector import (
        Q_DATABASE_COUNT,
        Q_GUCS,
        Q_INDEX_COUNTS,
        Q_OVERRIDES,
        Q_PARTITIONED_TABLES,
        Q_PREPARED_TXNS,
        Q_REPLICATION_SLOTS,
        Q_RUNNING_VACUUMS,
        Q_TABLE_COUNT,
        Q_TABLE_SIZES,
        Q_TABLE_STATS,
        Q_VERSION,
        Q_WRAPAROUND,
        Q_XMIN_BLOCKERS,
    )

    queries = [
        ("Q01: Server Version", Q_VERSION),
        ("Q02: Global GUCs", Q_GUCS),
        ("Q03: Table Stats (PG13+ shown)", Q_TABLE_STATS.format(insert_col="n_ins_since_vacuum")),
        ("Q04: Storage Overrides", Q_OVERRIDES),
        ("Q05: Table Sizes", Q_TABLE_SIZES),
        ("Q06: Running Vacuums", Q_RUNNING_VACUUMS),
        ("Q07: Wraparound", Q_WRAPAROUND),
        ("Q08: Database Count", Q_DATABASE_COUNT),
        ("Q09: xmin Blockers", Q_XMIN_BLOCKERS),
        ("Q10: Prepared Transactions", Q_PREPARED_TXNS),
        ("Q11: Replication Slots", Q_REPLICATION_SLOTS),
        ("Q12: Partitioned Tables", Q_PARTITIONED_TABLES),
        ("Q13: Index Counts", Q_INDEX_COUNTS),
        ("Q14: Table Count", Q_TABLE_COUNT),
    ]

    for label, sql in queries:
        print(f"-- {label}")
        print(sql.strip())
        print()
    return 0


def _run_advisor(args) -> int:
    import getpass

    try:
        import psycopg
    except ImportError:
        print("ERROR: psycopg3 is required. Install with: pip install 'psycopg[binary]'",
              file=sys.stderr)
        return 1

    from .collector import collect
    from .formatters import format_json_report, format_sql_fixes, format_text_report
    from .metrics import compute_derived_metrics
    from .platform import adapt_fix_for_platform, detect_platform
    from .rules import evaluate_rules

    # Build connection string
    if args.conninfo:
        conninfo = args.conninfo
    else:
        parts = [f"host={args.host}", f"port={args.port}", f"dbname={args.dbname}"]
        if args.user:
            parts.append(f"user={args.user}")
        if args.password:
            pwd = getpass.getpass("Password: ")
            parts.append(f"password={pwd}")
        conninfo = " ".join(parts)

    # Connect and collect
    try:
        conn = psycopg.connect(conninfo, autocommit=True)
    except Exception as e:
        print(f"ERROR: Could not connect to database: {e}", file=sys.stderr)
        return 1

    try:
        # Detect platform
        platform = detect_platform(conn)

        # Collect data
        ctx = collect(conn)
        ctx.platform = platform

        # Compute derived metrics
        compute_derived_metrics(ctx)

        # Evaluate rules
        skip_rules = set(r.upper() for r in args.skip_rules)
        findings = evaluate_rules(ctx, skip_rules=skip_rules)

        # Filter by pillar
        if args.pillars:
            allowed_pillars = {p.upper() for p in args.pillars}
            findings = [f for f in findings if f.rule.pillar in allowed_pillars]

        # Filter by severity
        severity_order = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
        if args.severity:
            min_sev = severity_order.get(args.severity.upper(), 2)
            findings = [f for f in findings if severity_order[f.rule.severity] <= min_sev]
        elif args.quiet:
            findings = [f for f in findings if f.rule.severity in ("CRITICAL", "WARNING")]

        # Adapt fixes for platform
        for f in findings:
            adapted_fix, platform_note = adapt_fix_for_platform(f.fix_sql, platform)
            f.fix_sql = adapted_fix
            f.platform_note = platform_note

        # Sort: CRITICAL first, then WARNING, then INFO
        findings.sort(key=lambda f: severity_order.get(f.rule.severity, 9))

        # Output
        if args.json or args.json_file:
            json_output = format_json_report(ctx, findings)
            if args.json_file:
                with open(args.json_file, "w") as fp:
                    fp.write(json_output)
                print(f"JSON report written to: {args.json_file}", file=sys.stderr)
            if args.json:
                print(json_output)
        else:
            report = format_text_report(ctx, findings)
            if args.output:
                with open(args.output, "w") as fp:
                    fp.write(report)
                print(f"Report written to: {args.output}", file=sys.stderr)
            else:
                print(report)

        # Generate fixes.sql
        if not args.no_fixes:
            fixes = format_sql_fixes(ctx, findings)
            with open(args.fixes, "w") as fp:
                fp.write(fixes)
            if not args.quiet:
                print(f"SQL fixes written to: {args.fixes}", file=sys.stderr)

        # Exit code based on severity
        if any(f.rule.severity == "CRITICAL" for f in findings):
            return 2
        elif any(f.rule.severity == "WARNING" for f in findings):
            return 1
        return 0

    finally:
        conn.close()
