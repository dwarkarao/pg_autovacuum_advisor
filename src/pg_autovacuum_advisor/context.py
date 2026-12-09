from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class GucValue:
    name: str
    setting: str
    unit: str | None
    boot_val: str | None
    reset_val: str | None
    source: str
    context: str

    @property
    def numeric(self) -> float | None:
        try:
            return float(self.setting)
        except (ValueError, TypeError):
            return None

    @property
    def is_default(self) -> bool:
        return self.source == "default"

    @property
    def is_explicitly_set(self) -> bool:
        return self.source != "default"


@dataclass
class TableStats:
    schema: str
    name: str
    n_live_tup: int
    n_dead_tup: int
    n_ins_since_vacuum: int | None  # PG13+
    n_mod_since_analyze: int
    last_autovacuum: Any | None
    last_autoanalyze: Any | None
    last_vacuum: Any | None
    last_analyze: Any | None
    autovacuum_count: int
    autoanalyze_count: int
    vacuum_count: int
    analyze_count: int


@dataclass
class TableSize:
    schema: str
    name: str
    reltuples: int
    relpages: int
    table_bytes: int
    total_bytes: int
    has_variable_width_cols: bool
    has_expression_indexes: bool
    relallvisible: int = 0

    @property
    def visibility_fraction(self) -> float | None:
        """Fraction of pages marked all-visible in the visibility map.
        None when relpages is 0 (empty or never-analyzed table)."""
        if self.relpages <= 0:
            return None
        return self.relallvisible / self.relpages


@dataclass
class RunningVacuum:
    pid: int
    table_name: str
    phase: str
    heap_blks_scanned: int
    heap_blks_total: int
    index_vacuum_count: int
    duration_seconds: float
    schema: str | None = None
    name: str | None = None

    def is_for(self, schema: str, name: str) -> bool:
        if self.schema is not None and self.name is not None:
            return (self.schema, self.name) == (schema, name)
        # Fallback for contexts built without schema/name: exact regclass text
        return self.table_name in (f"{schema}.{name}", name)


@dataclass
class WraparoundInfo:
    schema: str
    name: str
    xid_age: int
    mxid_age: int
    reltuples: int
    table_bytes: int


@dataclass
class XminBlocker:
    pid: int
    state: str
    backend_type: str
    xmin_age: int | None
    xid_age: int | None
    xact_duration_seconds: float | None
    state_duration_seconds: float | None
    query_preview: str


@dataclass
class PreparedTxn:
    gid: str
    owner: str
    xid_age: int
    prepared_duration_seconds: float


@dataclass
class ReplicationSlot:
    slot_name: str
    slot_type: str
    active: bool
    database: str | None
    xmin_age: int | None
    catalog_xmin_age: int | None


@dataclass
class Context:
    # Server info
    version_num: int = 0
    version_string: str = ""

    # Raw collected data
    gucs: dict[str, GucValue] = field(default_factory=dict)
    tables: list[TableStats] = field(default_factory=list)
    overrides: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    sizes: dict[tuple[str, str], TableSize] = field(default_factory=dict)
    running_vacuums: list[RunningVacuum] = field(default_factory=list)
    wraparound: list[WraparoundInfo] = field(default_factory=list)
    database_count: int = 1
    xmin_blockers: list[XminBlocker] = field(default_factory=list)
    prepared_txns: list[PreparedTxn] = field(default_factory=list)
    replication_slots: list[ReplicationSlot] = field(default_factory=list)
    partitioned_tables: dict[str, int] = field(default_factory=dict)
    index_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    table_count: int = 0

    # Derived metrics
    effective_cost_limit: int = 200
    effective_cost_delay_ms: float = 2.0
    per_worker_budget: float = 0.0
    read_throughput_mb_s: float = 0.0
    write_throughput_mb_s: float = 0.0
    effective_work_mem_mb: int = 64
    max_av_memory_mb: int = 0
    xmin_horizon_age: int | None = None
    total_table_bytes: int = 0

    # Platform
    platform: str = "self-hosted"  # "self-hosted" | "rds" | "aurora"

    # pg_stat_statements (optional; None when extension not installed)
    pgss_installed: bool = False
    pgss_total_wal_bytes: int | None = None
    pgss_upd_del_wal_bytes: int | None = None

    # Data quality: why some findings may be incomplete or less reliable.
    # Each entry is a human-readable sentence surfaced in every output format.
    collection_warnings: list[str] = field(default_factory=list)
    has_monitor_privileges: bool | None = None  # pg_monitor member or superuser
    stats_reset: Any | None = None              # pg_stat_database.stats_reset

    def guc_int(self, name: str, default: int = 0) -> int:
        guc = self.gucs.get(name)
        if guc is None:
            return default
        val = guc.numeric
        return int(val) if val is not None else default

    def guc_float(self, name: str, default: float = 0.0) -> float:
        guc = self.gucs.get(name)
        if guc is None:
            return default
        val = guc.numeric
        return val if val is not None else default

    def guc_str(self, name: str, default: str = "") -> str:
        guc = self.gucs.get(name)
        if guc is None:
            return default
        return guc.setting

    def effective_table_scale_factor(self, schema: str, name: str) -> float:
        override = self.overrides.get((schema, name), {})
        if "autovacuum_vacuum_scale_factor" in override:
            return float(override["autovacuum_vacuum_scale_factor"])
        return self.guc_float("autovacuum_vacuum_scale_factor", 0.2)

    def effective_analyze_scale_factor(self, schema: str, name: str) -> float:
        override = self.overrides.get((schema, name), {})
        if "autovacuum_analyze_scale_factor" in override:
            return float(override["autovacuum_analyze_scale_factor"])
        return self.guc_float("autovacuum_analyze_scale_factor", 0.1)

    def effective_insert_scale_factor(self, schema: str, name: str) -> float:
        override = self.overrides.get((schema, name), {})
        if "autovacuum_vacuum_insert_scale_factor" in override:
            return float(override["autovacuum_vacuum_insert_scale_factor"])
        return self.guc_float("autovacuum_vacuum_insert_scale_factor", 0.2)

    def table_has_autovacuum_disabled(self, schema: str, name: str) -> bool:
        override = self.overrides.get((schema, name), {})
        return override.get("autovacuum_enabled", "true").lower() == "false"

    def table_has_cost_override(self, schema: str, name: str) -> tuple[bool, str]:
        override = self.overrides.get((schema, name), {})
        parts = []
        if "autovacuum_vacuum_cost_limit" in override:
            parts.append(f"cost_limit={override['autovacuum_vacuum_cost_limit']}")
        if "autovacuum_vacuum_cost_delay" in override:
            parts.append(f"cost_delay={override['autovacuum_vacuum_cost_delay']}")
        return (bool(parts), ", ".join(parts))
