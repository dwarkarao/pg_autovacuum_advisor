from __future__ import annotations

import argparse
import logging
import os
import sys

from . import __version__

# Exit codes. 1 and 2 are findings; anything that prevents a complete run is 3,
# so CI never mistakes "could not run" for "ran and found warnings/criticals".
EXIT_OK = 0
EXIT_WARNING = 1
EXIT_CRITICAL = 2
EXIT_ERROR = 3
EXIT_INTERRUPTED = 130

APPLICATION_NAME = "pg_autovacuum_advisor"


class _Parser(argparse.ArgumentParser):
    """argparse exits 2 on usage errors, which would read as 'critical findings'."""

    def error(self, message: str):  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="pg-av-advisor",
        description=(
            "pg_autovacuum_advisor - PostgreSQL autovacuum configuration advisor. "
            "Connects to a live database, evaluates 38 rules across 5 pillars "
            "(Workers, Frequency, Throttling, Memory, Blockers) plus Safety, and produces "
            "findings with ready-to-run SQL fixes."
        ),
    )

    # Connection
    conn_group = parser.add_argument_group("Connection")
    conn_group.add_argument("-H", "--host", help="Database host (default: $PGHOST or local socket)")
    conn_group.add_argument("-p", "--port", type=int, help="Database port (default: $PGPORT or 5432)")
    conn_group.add_argument(
        "-d", "--dbname",
        help="Database name (default: $PGDATABASE; required unless --connection-string)",
    )
    conn_group.add_argument("-U", "--user", help="Database user (default: $PGUSER)")
    conn_group.add_argument(
        "--password", action="store_true",
        help="Prompt for password (or use $PGPASSWORD / ~/.pgpass)",
    )
    conn_group.add_argument(
        "--connection-string", dest="conninfo",
        help="Full connection URI or key=value string (postgresql://user@host:port/db)"
    )
    conn_group.add_argument(
        "--sslmode",
        choices=["disable", "allow", "prefer", "require", "verify-ca", "verify-full"],
        help="libpq sslmode (default: $PGSSLMODE or prefer). Use verify-full in production.",
    )
    conn_group.add_argument(
        "--connect-timeout", type=int, default=10, metavar="SECONDS",
        help="Give up connecting after this many seconds (default: 10)",
    )
    conn_group.add_argument(
        "--statement-timeout", type=int, default=30, metavar="SECONDS",
        help="Cancel any single collection query after this many seconds (default: 30)",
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

    if not args.conninfo and not args.dbname and not os.environ.get("PGDATABASE"):
        parser.error("Either --dbname, --connection-string, or $PGDATABASE is required")
    if args.connect_timeout < 1 or args.statement_timeout < 1:
        parser.error("--connect-timeout and --statement-timeout must be >= 1")

    try:
        return _run_advisor(args)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return EXIT_INTERRUPTED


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
    return EXIT_OK


def _dry_run() -> int:
    from . import collector as c
    from .platform import Q_DETECT_AURORA, Q_DETECT_RDS

    queries = [
        ("Platform: RDS detection", Q_DETECT_RDS),
        ("Platform: Aurora detection (expected to fail off Aurora)", Q_DETECT_AURORA),
        ("Q01: Server Version", c.Q_VERSION),
        ("Privileges: pg_monitor membership", c.Q_PRIVILEGES),
        ("Q02: Global GUCs", c.Q_GUCS),
        ("Stats reset time", c.Q_STATS_RESET),
        ("Q03: Table Stats (PG13+ shown)", c.Q_TABLE_STATS.format(insert_col="n_ins_since_vacuum")),
        ("Q04: Storage Overrides", c.Q_OVERRIDES),
        ("Q05: Table Sizes", c.Q_TABLE_SIZES),
        ("Q06: Running Vacuums", c.Q_RUNNING_VACUUMS),
        ("Q07: Wraparound", c.Q_WRAPAROUND),
        ("Q08: Database Count", c.Q_DATABASE_COUNT),
        ("Q09: xmin Blockers", c.Q_XMIN_BLOCKERS),
        ("Q10: Prepared Transactions", c.Q_PREPARED_TXNS),
        ("Q11: Replication Slots", c.Q_REPLICATION_SLOTS),
        ("Q12: Partitioned Tables", c.Q_PARTITIONED_TABLES),
        ("Q13: Index Counts", c.Q_INDEX_COUNTS),
        ("Q14: Table Count", c.Q_TABLE_COUNT),
        ("Optional: pg_stat_statements installed?", c.Q_PGSS_AVAILABLE),
        ("Optional: pg_stat_statements WAL (PG13+, only if installed)", c.Q_PGSS_WAL),
    ]

    print("-- All queries are read-only. The session also runs with")
    print("-- default_transaction_read_only=on, statement_timeout, and lock_timeout.")
    print()
    for label, sql in queries:
        print(f"-- {label}")
        print(sql.strip())
        print()
    return EXIT_OK


def connection_kwargs(args, password: str | None = None) -> dict:
    """libpq connection parameters for a safe, read-only, bounded session.

    Values are passed as keyword arguments (never string-concatenated), so
    passwords or names containing spaces or quotes are handled correctly.
    Unset values fall through to libpq's PG* environment variables / .pgpass.
    """
    kwargs: dict = {}
    for key, val in (
        ("host", args.host),
        ("port", args.port),
        ("dbname", args.dbname),
        ("user", args.user),
        ("sslmode", args.sslmode),
        ("password", password),
    ):
        if val is not None:
            kwargs[key] = val
    kwargs["connect_timeout"] = args.connect_timeout
    kwargs["application_name"] = APPLICATION_NAME
    # Enforced server-side for the whole session: the tool cannot write even by
    # mistake, and no query can run long or wait on locks against production.
    kwargs["options"] = " ".join([
        "-c default_transaction_read_only=on",
        f"-c statement_timeout={args.statement_timeout * 1000}",
        "-c lock_timeout=5000",
        "-c idle_in_transaction_session_timeout=60000",
    ])
    return kwargs


def _explain_db_error(exc: Exception) -> str:
    """One actionable sentence for the errors users actually hit."""
    sqlstate = getattr(exc, "sqlstate", None)
    text = str(exc).strip()
    if sqlstate == "42501":
        return (f"{text}\nHint: the advisor needs the pg_monitor role: "
                "GRANT pg_monitor TO <your_user>;")
    if sqlstate == "57014":
        return (f"{text}\nHint: a collection query hit --statement-timeout; "
                "raise it for very large catalogs (e.g. --statement-timeout 120).")
    return text


def _run_advisor(args) -> int:
    import getpass

    try:
        import psycopg
    except ImportError:
        print("ERROR: psycopg3 is required. Install with: pip install 'psycopg[binary]'",
              file=sys.stderr)
        return EXIT_ERROR

    from .collector import collect
    from .formatters import format_json_report, format_sql_fixes, format_text_report
    from .metrics import compute_derived_metrics
    from .platform import adapt_fix_for_platform, detect_platform
    from .rules import applicable_rules, evaluate_rules
    from .rules.models import RuleError

    password = getpass.getpass("Password: ") if args.password else None
    kwargs = connection_kwargs(args, password)

    try:
        conn = psycopg.connect(args.conninfo or "", autocommit=True, **kwargs)
    except psycopg.Error as e:
        print(f"ERROR: Could not connect to database: {_explain_db_error(e)}", file=sys.stderr)
        return EXIT_ERROR

    try:
        try:
            platform = detect_platform(conn)
            ctx = collect(conn)
        except psycopg.Error as e:
            print(f"ERROR: Data collection failed: {_explain_db_error(e)}", file=sys.stderr)
            return EXIT_ERROR
        ctx.platform = platform

        compute_derived_metrics(ctx)

        skip_rules = set(r.upper() for r in args.skip_rules)
        rule_errors: list[RuleError] = []
        findings = evaluate_rules(ctx, skip_rules=skip_rules, errors=rule_errors)
        rules_evaluated = len(applicable_rules(ctx, skip_rules))

        if args.pillars:
            allowed_pillars = {p.upper() for p in args.pillars}
            findings = [f for f in findings if f.rule.pillar in allowed_pillars]

        severity_order = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
        if args.severity:
            min_sev = severity_order.get(args.severity.upper(), 2)
            findings = [f for f in findings if severity_order[f.rule.severity] <= min_sev]
        elif args.quiet:
            findings = [f for f in findings if f.rule.severity in ("CRITICAL", "WARNING")]

        for f in findings:
            adapted_fix, platform_note = adapt_fix_for_platform(f.fix_sql, platform)
            f.fix_sql = adapted_fix
            f.platform_note = platform_note

        # Stable order: severity, then rule id, then table
        findings.sort(key=lambda f: (
            severity_order.get(f.rule.severity, 9), f.rule.id, f.table or ("", ""),
        ))

        if args.json or args.json_file:
            json_output = format_json_report(ctx, findings, rule_errors, rules_evaluated)
            if args.json_file:
                _write_file(args.json_file, json_output)
                print(f"JSON report written to: {args.json_file}", file=sys.stderr)
            if args.json:
                print(json_output)
        if not args.json:
            report = format_text_report(ctx, findings, rule_errors, rules_evaluated)
            if args.output:
                _write_file(args.output, report)
                print(f"Report written to: {args.output}", file=sys.stderr)
            else:
                print(report)

        if not args.no_fixes:
            _write_file(args.fixes, format_sql_fixes(ctx, findings))
            if not args.quiet:
                print(f"SQL fixes written to: {args.fixes}", file=sys.stderr)

        if ctx.collection_warnings or rule_errors:
            print(
                f"WARNING: report is incomplete ({len(ctx.collection_warnings)} collection "
                f"warning(s), {len(rule_errors)} rule error(s)); see DATA QUALITY section.",
                file=sys.stderr,
            )

        if any(f.rule.severity == "CRITICAL" for f in findings):
            return EXIT_CRITICAL
        if any(f.rule.severity == "WARNING" for f in findings):
            return EXIT_WARNING
        return EXIT_OK

    except OSError as e:
        print(f"ERROR: Could not write output: {e}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()


def _write_file(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8") as fp:
        fp.write(content)
        if not content.endswith("\n"):
            fp.write("\n")
