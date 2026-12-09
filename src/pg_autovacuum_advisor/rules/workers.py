from __future__ import annotations

from .models import Rule

WORKER_RULES: list[Rule] = [
    Rule(
        id="G02",
        title="Workers Low for Workload",
        pillar="WORKERS",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_int("autovacuum_max_workers", 3) == 3 and ctx.table_count > 50
        ),
        message=lambda ctx: (
            f"autovacuum_max_workers=3 (default) with {ctx.table_count} tables. "
            "A single busy table can monopolize all workers. With partitioned tables, "
            "more workers enable parallel vacuum across partitions. "
            "Consider 5-8 for medium systems, or ~25% of vCPU count for large ones."
        ),
        fix=lambda ctx: None,
        source=(
            "community heuristic - https://www.citusdata.com/blog/2016/11/04/autovacuum-not-the-enemy/; "
            "https://postgres.fm/episodes/autovacuum (discussion of worker sizing); "
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-MAX-WORKERS"
        ),
        caveats=(
            "Before PG18, changing autovacuum_max_workers requires a server restart. "
            "On PG18+ it can be raised with a reload, up to autovacuum_worker_slots "
            "(which itself requires a restart). Also increase cost_limit proportionally - see G03."
        ),
    ),
    Rule(
        id="G03",
        title="Workers High Without Cost Limit Increase",
        pillar="WORKERS",
        severity="WARNING",
        applies_to="GLOBAL",
        pg_min=0,
        pg_max=0,
        condition=lambda ctx: (
            ctx.guc_int("autovacuum_max_workers", 3) > 3
            and ctx.effective_cost_limit <= 200
        ),
        message=lambda ctx: (
            f"autovacuum_max_workers={ctx.guc_int('autovacuum_max_workers', 3)} but effective "
            f"cost_limit is only {ctx.effective_cost_limit}. The cost budget is shared: each "
            f"worker gets ~{ctx.per_worker_budget:.0f} cost units before sleeping. More workers "
            "without more budget = each worker runs slower. "
            f"Raise cost_limit proportionally (e.g., {ctx.guc_int('autovacuum_max_workers', 3) * 200})."
        ),
        fix=lambda ctx: (
            f"ALTER SYSTEM SET autovacuum_vacuum_cost_limit = "
            f"{ctx.guc_int('autovacuum_max_workers', 3) * 200};\n"
            "SELECT pg_reload_conf();"
        ),
        source=(
            "https://www.postgresql.org/docs/current/runtime-config-autovacuum.html#GUC-AUTOVACUUM-VACUUM-COST-LIMIT "
            "(cost limit 'is distributed proportionally among the running autovacuum workers'); "
            "https://www.enterprisedb.com/blog/autovacuum-tuning-basics"
        ),
    ),
]
