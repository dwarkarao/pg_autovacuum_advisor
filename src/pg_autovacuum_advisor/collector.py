from __future__ import annotations

import logging

from .context import (
    Context,
    GucValue,
    PreparedTxn,
    ReplicationSlot,
    RunningVacuum,
    TableSize,
    TableStats,
    WraparoundInfo,
    XminBlocker,
)

logger = logging.getLogger(__name__)

Q_VERSION = """
SELECT current_setting('server_version_num')::int AS version_num,
       current_setting('server_version') AS version_string;
"""

Q_GUCS = """
SELECT name, setting, unit, boot_val, reset_val, source, context
FROM pg_settings
WHERE name LIKE '%vacuum%'
   OR name IN ('maintenance_work_mem', 'shared_buffers', 'track_counts');
"""

Q_TABLE_STATS = """
SELECT schemaname, relname,
       n_live_tup, n_dead_tup,
       {insert_col},
       n_mod_since_analyze,
       last_autovacuum, last_autoanalyze,
       last_vacuum, last_analyze,
       autovacuum_count, autoanalyze_count,
       vacuum_count, analyze_count
FROM pg_stat_user_tables;
"""

Q_OVERRIDES = """
SELECT n.nspname AS schemaname, c.relname,
       (pg_options_to_table(c.reloptions)).option_name,
       (pg_options_to_table(c.reloptions)).option_value
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND c.reloptions IS NOT NULL
  AND n.nspname NOT IN ('pg_catalog', 'information_schema');
"""

Q_TABLE_SIZES = """
SELECT n.nspname AS schemaname, c.relname,
       c.reltuples::bigint AS reltuples,
       c.relpages,
       c.relallvisible,
       pg_relation_size(c.oid) AS table_bytes,
       pg_total_relation_size(c.oid) AS total_bytes,
       EXISTS (
         SELECT 1 FROM pg_attribute a
         JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
           AND t.typname IN ('json','jsonb','text','bytea','xml','hstore')
       ) AS has_variable_width_cols,
       EXISTS (
         SELECT 1 FROM pg_index i
         WHERE i.indrelid = c.oid AND i.indexprs IS NOT NULL
       ) AS has_expression_indexes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog', 'information_schema');
"""

Q_PRIVILEGES = """
SELECT r.rolsuper
       OR pg_has_role(current_user, 'pg_monitor', 'USAGE')
       OR pg_has_role(current_user, 'rds_superuser', 'USAGE') AS ok
FROM pg_roles r
WHERE r.rolname = current_user;
"""

Q_PRIVILEGES_NO_RDS = """
SELECT r.rolsuper OR pg_has_role(current_user, 'pg_monitor', 'USAGE') AS ok
FROM pg_roles r
WHERE r.rolname = current_user;
"""

Q_STATS_RESET = """
SELECT stats_reset,
       EXTRACT(EPOCH FROM (now() - stats_reset)) AS seconds_since_reset
FROM pg_stat_database
WHERE datname = current_database();
"""

Q_PGSS_AVAILABLE = """
SELECT EXISTS (
  SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'
) AS installed;
"""

Q_PGSS_WAL = """
SELECT
  sum(wal_bytes) FILTER (
    WHERE upper(left(ltrim(query), 6)) IN ('UPDATE', 'DELETE')
       OR upper(left(ltrim(query), 6)) = 'INSERT'
  ) AS dml_wal_bytes,
  sum(wal_bytes) FILTER (
    WHERE upper(left(ltrim(query), 6)) IN ('UPDATE', 'DELETE')
  ) AS upd_del_wal_bytes,
  sum(wal_bytes) AS total_wal_bytes
FROM pg_stat_statements;
"""

Q_RUNNING_VACUUMS = """
SELECT v.pid, v.relid::regclass AS table_name, v.phase,
       v.heap_blks_scanned, v.heap_blks_total,
       v.index_vacuum_count,
       EXTRACT(EPOCH FROM (now() - a.xact_start)) AS duration_seconds,
       n.nspname AS schemaname, c.relname
FROM pg_stat_progress_vacuum v
JOIN pg_stat_activity a ON a.pid = v.pid
JOIN pg_class c ON c.oid = v.relid
JOIN pg_namespace n ON n.oid = c.relnamespace
-- the view is cluster-wide; relid is only meaningful in the current database
WHERE v.datid = (SELECT oid FROM pg_database WHERE datname = current_database());
"""

Q_WRAPAROUND = """
SELECT n.nspname AS schemaname, c.relname,
       age(c.relfrozenxid) AS xid_age,
       mxid_age(c.relminmxid) AS mxid_age,
       c.reltuples::bigint,
       pg_relation_size(c.oid) AS table_bytes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
ORDER BY age(c.relfrozenxid) DESC;
"""

Q_DATABASE_COUNT = """
SELECT count(*) AS database_count
FROM pg_database
WHERE datallowconn AND NOT datistemplate;
"""

Q_XMIN_BLOCKERS = """
SELECT pid, state, backend_type,
       age(backend_xmin) AS xmin_age,
       age(backend_xid) AS xid_age,
       EXTRACT(EPOCH FROM (now() - xact_start)) AS xact_duration_seconds,
       EXTRACT(EPOCH FROM (now() - state_change)) AS state_duration_seconds,
       left(query, 100) AS query_preview
FROM pg_stat_activity
WHERE (backend_xmin IS NOT NULL OR backend_xid IS NOT NULL)
  AND pid <> pg_backend_pid()
ORDER BY age(COALESCE(backend_xmin, backend_xid)) DESC
LIMIT 20;
"""

Q_PREPARED_TXNS = """
SELECT gid, owner,
       age(transaction) AS xid_age,
       EXTRACT(EPOCH FROM (now() - prepared)) AS prepared_duration_seconds
FROM pg_prepared_xacts
ORDER BY age(transaction) DESC;
"""

Q_REPLICATION_SLOTS = """
SELECT slot_name, slot_type, active, database,
       age(xmin) AS slot_xmin_age,
       age(catalog_xmin) AS slot_catalog_xmin_age
FROM pg_replication_slots
ORDER BY COALESCE(age(xmin), age(catalog_xmin)) DESC NULLS LAST;
"""

Q_PARTITIONED_TABLES = """
SELECT pn.nspname AS parent_schema, pc.relname AS parent_table,
       count(*) AS partition_count
FROM pg_inherits i
JOIN pg_class pc ON pc.oid = i.inhparent
JOIN pg_class cc ON cc.oid = i.inhrelid
JOIN pg_namespace pn ON pn.oid = pc.relnamespace
WHERE pn.nspname NOT IN ('pg_catalog', 'information_schema')
GROUP BY pn.nspname, pc.relname;
"""

Q_INDEX_COUNTS = """
SELECT n.nspname AS schemaname, c.relname,
       count(i.indexrelid) AS index_count
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_index i ON i.indrelid = c.oid
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
GROUP BY n.nspname, c.relname;
"""

Q_TABLE_COUNT = """
SELECT count(*) AS table_count
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog', 'information_schema');
"""


def collect(conn) -> Context:
    """Run all collection queries and return a populated Context."""
    ctx = Context()

    _collect_version(conn, ctx)
    _collect_privileges(conn, ctx)
    _collect_gucs(conn, ctx)
    _collect_stats_reset(conn, ctx)
    _collect_table_stats(conn, ctx)
    _collect_overrides(conn, ctx)
    _collect_table_sizes(conn, ctx)
    _collect_running_vacuums(conn, ctx)
    _collect_wraparound(conn, ctx)
    _collect_database_count(conn, ctx)
    _collect_xmin_blockers(conn, ctx)
    _collect_prepared_txns(conn, ctx)
    _collect_replication_slots(conn, ctx)
    _collect_partitioned_tables(conn, ctx)
    _collect_index_counts(conn, ctx)
    _collect_table_count(conn, ctx)
    _collect_pgss_wal(conn, ctx)

    return ctx


def _collect_version(conn, ctx: Context) -> None:
    row = conn.execute(Q_VERSION).fetchone()
    ctx.version_num = row[0]
    ctx.version_string = row[1]
    logger.info(f"PostgreSQL version: {ctx.version_string} ({ctx.version_num})")


def _collect_gucs(conn, ctx: Context) -> None:
    rows = conn.execute(Q_GUCS).fetchall()
    for row in rows:
        guc = GucValue(
            name=row[0],
            setting=row[1],
            unit=row[2],
            boot_val=row[3],
            reset_val=row[4],
            source=row[5],
            context=row[6],
        )
        ctx.gucs[guc.name] = guc


def _collect_table_stats(conn, ctx: Context) -> None:
    insert_col = (
        "n_ins_since_vacuum" if ctx.version_num >= 130000 else "NULL AS n_ins_since_vacuum"
    )
    query = Q_TABLE_STATS.format(insert_col=insert_col)
    rows = conn.execute(query).fetchall()
    for row in rows:
        ts = TableStats(
            schema=row[0],
            name=row[1],
            n_live_tup=row[2] or 0,
            n_dead_tup=row[3] or 0,
            n_ins_since_vacuum=row[4],
            n_mod_since_analyze=row[5] or 0,
            last_autovacuum=row[6],
            last_autoanalyze=row[7],
            last_vacuum=row[8],
            last_analyze=row[9],
            autovacuum_count=row[10] or 0,
            autoanalyze_count=row[11] or 0,
            vacuum_count=row[12] or 0,
            analyze_count=row[13] or 0,
        )
        ctx.tables.append(ts)


def _collect_overrides(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_OVERRIDES).fetchall()
        for row in rows:
            key = (row[0], row[1])
            if key not in ctx.overrides:
                ctx.overrides[key] = {}
            ctx.overrides[key][row[2]] = row[3]
    except Exception as e:
        _gap(ctx, "storage overrides", e)


def _collect_table_sizes(conn, ctx: Context) -> None:
    rows = conn.execute(Q_TABLE_SIZES).fetchall()
    for row in rows:
        ts = TableSize(
            schema=row[0],
            name=row[1],
            reltuples=row[2] or 0,
            relpages=row[3] or 0,
            relallvisible=row[4] or 0,
            table_bytes=row[5] or 0,
            total_bytes=row[6] or 0,
            has_variable_width_cols=row[7],
            has_expression_indexes=row[8],
        )
        ctx.sizes[(ts.schema, ts.name)] = ts


def _collect_pgss_wal(conn, ctx: Context) -> None:
    """Optional: WAL breakdown from pg_stat_statements (PG13+ wal_bytes).

    Skipped silently when the extension is not installed. The tool never
    requires pg_stat_statements; this only corroborates write-churn findings.
    """
    if ctx.version_num < 130000:
        return
    try:
        row = conn.execute(Q_PGSS_AVAILABLE).fetchone()
        if not row or not row[0]:
            return
        ctx.pgss_installed = True
        row = conn.execute(Q_PGSS_WAL).fetchone()
        if row and row[2] is not None:
            ctx.pgss_upd_del_wal_bytes = int(row[1] or 0)
            ctx.pgss_total_wal_bytes = int(row[2])
    except Exception as e:
        _gap(ctx, "pg_stat_statements WAL stats", e)


def _collect_running_vacuums(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_RUNNING_VACUUMS).fetchall()
        for row in rows:
            rv = RunningVacuum(
                pid=row[0],
                table_name=str(row[1]),
                phase=row[2] or "",
                heap_blks_scanned=row[3] or 0,
                heap_blks_total=row[4] or 0,
                index_vacuum_count=row[5] or 0,
                duration_seconds=float(row[6] or 0),
                schema=row[7],
                name=row[8],
            )
            ctx.running_vacuums.append(rv)
    except Exception as e:
        _gap(ctx, "running vacuums", e)


def _collect_wraparound(conn, ctx: Context) -> None:
    rows = conn.execute(Q_WRAPAROUND).fetchall()
    for row in rows:
        wi = WraparoundInfo(
            schema=row[0],
            name=row[1],
            xid_age=row[2] or 0,
            mxid_age=row[3] or 0,
            reltuples=row[4] or 0,
            table_bytes=row[5] or 0,
        )
        ctx.wraparound.append(wi)


def _collect_database_count(conn, ctx: Context) -> None:
    row = conn.execute(Q_DATABASE_COUNT).fetchone()
    ctx.database_count = row[0]


def _collect_xmin_blockers(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_XMIN_BLOCKERS).fetchall()
        for row in rows:
            xb = XminBlocker(
                pid=row[0],
                state=row[1] or "",
                backend_type=row[2] or "",
                xmin_age=row[3],
                xid_age=row[4],
                xact_duration_seconds=float(row[5]) if row[5] else None,
                state_duration_seconds=float(row[6]) if row[6] else None,
                query_preview=row[7] or "",
            )
            ctx.xmin_blockers.append(xb)
    except Exception as e:
        _gap(ctx, "xmin blockers", e)


def _collect_prepared_txns(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_PREPARED_TXNS).fetchall()
        for row in rows:
            pt = PreparedTxn(
                gid=row[0],
                owner=row[1],
                xid_age=row[2] or 0,
                prepared_duration_seconds=float(row[3] or 0),
            )
            ctx.prepared_txns.append(pt)
    except Exception as e:
        _gap(ctx, "prepared transactions", e)


def _collect_replication_slots(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_REPLICATION_SLOTS).fetchall()
        for row in rows:
            rs = ReplicationSlot(
                slot_name=row[0],
                slot_type=row[1],
                active=row[2],
                database=row[3],
                xmin_age=row[4],
                catalog_xmin_age=row[5],
            )
            ctx.replication_slots.append(rs)
    except Exception as e:
        _gap(ctx, "replication slots", e)


def _collect_partitioned_tables(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_PARTITIONED_TABLES).fetchall()
        for row in rows:
            key = f"{row[0]}.{row[1]}"
            ctx.partitioned_tables[key] = row[2]
    except Exception as e:
        _gap(ctx, "partitioned tables", e)


def _collect_index_counts(conn, ctx: Context) -> None:
    try:
        rows = conn.execute(Q_INDEX_COUNTS).fetchall()
        for row in rows:
            ctx.index_counts[(row[0], row[1])] = row[2] or 0
    except Exception as e:
        _gap(ctx, "index counts", e)


def _collect_table_count(conn, ctx: Context) -> None:
    row = conn.execute(Q_TABLE_COUNT).fetchone()
    ctx.table_count = row[0]


def _gap(ctx: Context, what: str, exc: Exception) -> None:
    """Record a collection gap: logged, and surfaced in every report format."""
    msg = f"Could not collect {what}: {type(exc).__name__}: {str(exc).strip()}"
    logger.warning(msg)
    ctx.collection_warnings.append(msg)


def _collect_privileges(conn, ctx: Context) -> None:
    try:
        try:
            row = conn.execute(Q_PRIVILEGES).fetchone()
        except Exception:
            # pg_has_role() raises if the rds_superuser role does not exist
            row = conn.execute(Q_PRIVILEGES_NO_RDS).fetchone()
        ctx.has_monitor_privileges = bool(row and row[0])
    except Exception as e:
        _gap(ctx, "role privileges", e)
        return
    if not ctx.has_monitor_privileges:
        ctx.collection_warnings.append(
            "Connected role is not a member of pg_monitor (or superuser). Other sessions' "
            "backend_xmin, queries and vacuum progress are hidden, so blocker (B01-B04) and "
            "long-running vacuum (T14) findings may be missing. Fix: GRANT pg_monitor TO "
            "<role>;"
        )


def _collect_stats_reset(conn, ctx: Context) -> None:
    try:
        row = conn.execute(Q_STATS_RESET).fetchone()
    except Exception as e:
        _gap(ctx, "statistics reset time", e)
        return
    if not row or row[0] is None:
        return
    ctx.stats_reset = row[0]
    if row[1] is not None and float(row[1]) < 86400:
        hours = float(row[1]) / 3600
        ctx.collection_warnings.append(
            f"Statistics for this database were reset {hours:.1f} hours ago ({row[0]}). "
            "Dead-tuple counts and last-vacuum times reflect only that window, so "
            "frequency findings (T06-T10) are less reliable until stats accumulate."
        )
