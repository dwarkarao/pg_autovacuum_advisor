from pg_autovacuum_advisor.platform import adapt_fix_for_platform, detect_platform


class _Cur:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self, rds: bool, aurora: bool):
        self.rds, self.aurora = rds, aurora

    def execute(self, sql):
        if "rds_superuser" in sql:
            return _Cur((self.rds,))
        if "aurora_version" in sql:
            if not self.aurora:
                raise RuntimeError("function aurora_version() does not exist")
            return _Cur(("18.6",))
        raise AssertionError(sql)


def test_detect_platform():
    assert detect_platform(FakeConn(rds=False, aurora=False)) == "self-hosted"
    assert detect_platform(FakeConn(rds=True, aurora=False)) == "rds"
    assert detect_platform(FakeConn(rds=True, aurora=True)) == "aurora"


def test_detect_platform_query_failure_defaults_self_hosted():
    class Broken:
        def execute(self, sql):
            raise RuntimeError("boom")
    assert detect_platform(Broken()) == "self-hosted"


def test_self_hosted_fix_unchanged():
    sql = "ALTER SYSTEM SET autovacuum_naptime = '15s';\nSELECT pg_reload_conf();"
    assert adapt_fix_for_platform(sql, "self-hosted") == (sql, None)


def test_rds_alter_system_becomes_parameter_group_note():
    sql = "ALTER SYSTEM SET autovacuum_naptime = '15s';\nSELECT pg_reload_conf();"
    fix, note = adapt_fix_for_platform(sql, "rds")
    assert fix is None
    assert "Parameter Group" in note and "autovacuum_naptime = 15s" in note


def test_rds_alter_table_passes_through():
    sql = "ALTER TABLE public.t SET (autovacuum_vacuum_scale_factor = 0.01);"
    assert adapt_fix_for_platform(sql, "aurora") == (sql, None)


def test_none_fix():
    assert adapt_fix_for_platform(None, "rds") == (None, None)
