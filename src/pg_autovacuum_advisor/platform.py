from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


Q_DETECT_RDS = "SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname = 'rds_superuser')"
Q_DETECT_AURORA = "SELECT aurora_version()"


def detect_platform(conn) -> str:
    """Detect if connected to RDS, Aurora, or self-hosted PostgreSQL."""
    try:
        row = conn.execute(Q_DETECT_RDS).fetchone()
        is_rds = row[0]
    except Exception:
        return "self-hosted"

    if not is_rds:
        return "self-hosted"

    # Try Aurora-specific function
    try:
        conn.execute(Q_DETECT_AURORA)
        return "aurora"
    except Exception:
        pass

    return "rds"


def adapt_fix_for_platform(fix_sql: str | None, platform: str) -> tuple[str | None, str | None]:
    """Return (fix_sql, platform_note) adapted for the detected platform.

    For self-hosted: returns fix as-is, no note.
    For RDS/Aurora: ALTER SYSTEM becomes Parameter Group guidance,
                   ALTER TABLE works directly.
    """
    if fix_sql is None:
        return None, None

    if platform == "self-hosted":
        return fix_sql, None

    # RDS/Aurora: ALTER SYSTEM is blocked
    if "ALTER SYSTEM" in fix_sql:
        lines = fix_sql.strip().split("\n")
        param_guidance = []
        table_statements = []

        for line in lines:
            line = line.strip().rstrip(";")
            if line.startswith("ALTER SYSTEM SET"):
                parts = line.replace("ALTER SYSTEM SET", "").strip()
                if "=" in parts:
                    param, value = parts.split("=", 1)
                    clean_val = value.strip().strip("'")
                    param_guidance.append(f"  {param.strip()} = {clean_val}")
                else:
                    tokens = parts.split()
                    if len(tokens) >= 2:
                        clean_val = tokens[1].strip("'")
                        param_guidance.append(f"  {tokens[0]} = {clean_val}")
            elif "pg_reload_conf" in line:
                continue
            else:
                table_statements.append(line + ";")

        note = "RDS/Aurora: ALTER SYSTEM is not available. Set in Parameter Group:"
        if param_guidance:
            note += "\n" + "\n".join(param_guidance)
            note += "\n  (Dynamic parameters apply immediately; static ones require reboot)"

        remaining_sql = "\n".join(table_statements) if table_statements else None
        return remaining_sql, note

    # ALTER TABLE works on RDS/Aurora
    return fix_sql, None
