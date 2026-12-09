import argparse

import pytest

from pg_autovacuum_advisor import cli


def _args(**kw):
    ns = cli.build_parser().parse_args(["-d", "db"])
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


def test_list_rules_and_dry_run(capsys):
    assert cli.main(["--list-rules"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.count("\n") == 40  # header + rule + 38 rules
    assert cli.main(["--dry-run"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "pg_stat_statements" in out and "default_transaction_read_only" in out


def test_usage_error_exits_3_not_2(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--no-such-flag"])
    assert exc.value.code == cli.EXIT_ERROR


def test_missing_dbname_is_usage_error(monkeypatch):
    monkeypatch.delenv("PGDATABASE", raising=False)
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == cli.EXIT_ERROR


def test_connection_failure_exits_3(capsys, monkeypatch):
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "2")
    rc = cli.main(["-H", "127.0.0.1", "-p", "1", "-d", "x", "--connect-timeout", "2", "--no-fixes"])
    assert rc == cli.EXIT_ERROR
    assert "Could not connect" in capsys.readouterr().err


def test_connection_kwargs_safe_session():
    kw = cli.connection_kwargs(_args(host="h", port=6543, user="u", sslmode="verify-full",
                                     statement_timeout=45), password="p w'\"")
    assert kw["host"] == "h" and kw["port"] == 6543 and kw["user"] == "u"
    assert kw["password"] == "p w'\""  # passed verbatim, never string-concatenated
    assert kw["sslmode"] == "verify-full"
    assert kw["application_name"] == "pg_autovacuum_advisor"
    assert "default_transaction_read_only=on" in kw["options"]
    assert "statement_timeout=45000" in kw["options"]


def test_connection_kwargs_leaves_env_defaults_alone():
    kw = cli.connection_kwargs(_args(dbname=None))
    for key in ("host", "port", "dbname", "user", "password", "sslmode"):
        assert key not in kw  # libpq falls back to PG* env vars / .pgpass


def test_explain_permission_error():
    class E(Exception):
        sqlstate = "42501"
    assert "GRANT pg_monitor" in cli._explain_db_error(E("permission denied"))


def test_parser_is_argparse():
    assert isinstance(cli.build_parser(), argparse.ArgumentParser)
