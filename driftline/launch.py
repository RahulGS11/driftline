"""Launch driftline's transaction monitoring workspace."""

import argparse
from contextlib import nullcontext
from getpass import getpass
import os
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parents[1]
CORE = HERE
TABLES = ("customers", "accounts", "transactions", "cases", "alerts", "alert_transactions", "investigations",
          "tool_calls", "analyst_reviews")
LIVE_TABLES = ("live_feed", "live_receipts", "live_jobs")


def schema_body(path):
    return "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if line not in {"BEGIN;", "COMMIT;"})


class InstallerConnection:
    def __init__(self, connection):
        self.connection = connection

    def begin(self):
        return nullcontext(self.connection)


def install(database, username, password, catalog):
    import psycopg
    from psycopg import sql
    from sqlalchemy import text
    from driftline.ingest.database import connect, seed_catalog
    from driftline.ingest.payments import read_catalog

    options = dict(
        host=os.getenv("DRIFTLINE_DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DRIFTLINE_DB_PORT", "5432")),
        user=username, password=password, connect_timeout=5,
    )
    coverage, accounts = read_catalog(catalog)
    with psycopg.connect(dbname="postgres", autocommit=True, **options) as admin:
        admin.execute("SELECT pg_advisory_lock(385220)")
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone() is None:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    engine = connect(password, database=database, username=username)
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(385220)"))
            present = {
                row[0] for row in conn.execute(text("""
                    SELECT tablename FROM pg_tables WHERE schemaname = 'public'
                """))
            }
            core = present.intersection(TABLES)
            live = present.intersection(LIVE_TABLES)
            if (core and core != set(TABLES)) or (live and (live != set(LIVE_TABLES) or core != set(TABLES))):
                raise ValueError("The replay database has a partial schema. Use a fresh driftline_live suffix database.")
            if not core:
                # No driver placeholders are used in the packaged PostgreSQL source files.
                with conn.connection.driver_connection.cursor() as cursor:
                    cursor.execute(schema_body(CORE / "sql" / "driftline_schema.sql"))
            if not live:
                with conn.connection.driver_connection.cursor() as cursor:
                    for name in ("driftline_rules.sql", "driftline_batch.sql", "driftline_case_report.sql", "live_schema.sql"):
                        cursor.execute(schema_body(CORE / "sql" / name))
            if conn.execute(text("SELECT 1 FROM public.live_feed WHERE singleton")).scalar_one_or_none() is None:
                seed_catalog(InstallerConnection(conn), coverage, accounts)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="driftline_live")
    parser.add_argument("--catalog", type=Path, default=CORE / "fixtures" / "accounts.json")
    parser.add_argument("--port", type=int, default=8502)
    parser.add_argument("--bind", default="127.0.0.1", help="Local server bind address")
    parser.add_argument("--no-llm", action="store_true", help="Use deterministic investigations")
    parser.add_argument("--rules", choices=("v1", "v2"), default="v1")
    parser.add_argument("--lab", action="store_true", help="With --legacy, use the SQLite lab")
    parser.add_argument("--legacy", action="store_true", help="Open the archived Streamlit interface")
    parser.add_argument("--discovery", action="store_true", help="Use the recipient-discovery prompt with Ollama")
    args = parser.parse_args()
    if not re.fullmatch(r"driftline_live(?:_[a-z0-9]+)*", args.database) or len(args.database) > 63:
        raise SystemExit("Use driftline_live or a driftline_live suffix database.")
    if not 1024 <= args.port <= 65535:
        raise SystemExit("Use a local port between 1024 and 65535.")
    if not args.legacy:
        import uvicorn
        from driftline.web.server import api

        if args.no_llm:
            os.environ["DRIFTLINE_NO_LLM"] = "1"
        uvicorn.run(api(), host=args.bind, port=args.port)
        return 0
    from importlib.util import find_spec

    if not all(find_spec(name) for name in ("streamlit", "plotly")):
        raise SystemExit('Install the archived interface with python -m pip install -e ".[legacy]".')
    environment = os.environ.copy()
    environment.setdefault("DRIFTLINE_START_PAGE", "Rule Optimisation")
    if args.lab:
        environment["DRIFTLINE_LAB_ONLY"] = "1"
    else:
        username = os.environ.get("DRIFTLINE_DB_USER", "postgres")
        password = os.getenv("DRIFTLINE_DB_PASSWORD") or getpass("Local PostgreSQL password: ")
        if not password:
            raise SystemExit("Enter the local PostgreSQL password.")
        environment.update(DRIFTLINE_DB_PASSWORD=password, DRIFTLINE_LIVE_DB=args.database,
                           DRIFTLINE_RULE_VERSION=args.rules)
        import psycopg
        from sqlalchemy.exc import SQLAlchemyError

        try:
            install(args.database, username, password, args.catalog)
        except (OSError, ValueError, KeyError, psycopg.Error, SQLAlchemyError) as exc:
            raise SystemExit(f"Database setup stopped. {exc}") from None

    if args.no_llm:
        environment["DRIFTLINE_NO_LLM"] = "1"
    if args.discovery:
        environment["DRIFTLINE_DISCOVERY"] = "1"
    command = [
        sys.executable, "-m", "streamlit", "run", str(HERE / "app.py"),
        "--server.port", str(args.port), "--server.address", args.bind,
    ]
    print(f"Starting driftline at http://127.0.0.1:{args.port}/", flush=True)
    try:
        return subprocess.call(command, cwd=HERE, env=environment)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
