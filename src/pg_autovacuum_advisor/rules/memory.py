from __future__ import annotations

from .models import Rule

MEMORY_RULES: list[Rule] = [
    Rule(
        id="G14",
        title="Work Mem Inherited — PG17+ Risk",
        pillar="MEMORY",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=170000,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_int("autovacuum_work_mem", -1) == -1
            and ctx.guc_int("maintenance_work_mem", 65536) > 1048576  # > 1GB in kB
        ),
        message=lambda ctx: (
            f"PG17+ removed the silent 1GB per-worker memory cap. "
            f"autovacuum_work_mem=-1 inherits maintenance_work_mem="
            f"{ctx.guc_int('maintenance_work_mem', 65536) // 1024}MB. "
            f"With {ctx.guc_int('autovacuum_max_workers', 3)} workers, worst-case memory = "
            f"{ctx.max_av_memory_mb}MB. Risk of OOM. Set autovacuum_work_mem explicitly."
        ),
        fix=lambda ctx: (
            "ALTER SYSTEM SET autovacuum_work_mem = '512MB';\n"
            "SELECT pg_reload_conf();"
        ),
        source=(
            "https://www.postgresql.org/docs/17/release-17.html — removed silent 1GB cap; "
            "Nikolay Samokhvalov (postgres.fm): 'must limit memory for autovacuum in advance "
            "because before PG17 workers silently limit themselves with 1GB'"
        ),
        caveats="Adjust based on available RAM. Suggestion: RAM / (4 * max_workers) or 256MB-1GB.",
    ),
    Rule(
        id="G15",
        title="Work Mem Inherited — Unclear Coupling",
        pillar="MEMORY",
        severity="INFO",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: ctx.guc_int("autovacuum_work_mem", -1) == -1,
        message=lambda ctx: (
            f"autovacuum_work_mem=-1 inherits from maintenance_work_mem="
            f"{ctx.guc_int('maintenance_work_mem', 65536) // 1024}MB. "
            "This coupling means changing maintenance_work_mem (e.g., for faster index builds) "
            "silently changes autovacuum memory budget. Set autovacuum_work_mem explicitly "
            "to decouple these concerns."
        ),
        fix=lambda ctx: (
            f"ALTER SYSTEM SET autovacuum_work_mem = "
            f"'{ctx.guc_int('maintenance_work_mem', 65536) // 1024}MB';\n"
            "SELECT pg_reload_conf();"
        ),
        source=(
            "community heuristic — Nikolay Samokhvalov (postgres.fm): "
            "'set it explicitly, minus 1 sucks in all senses'; "
            "Michael Christofides (postgres.fm): 'set it explicitly, even if you plan to keep "
            "it the same as your maintenance_work_mem'"
        ),
    ),
]
