"""Raw SQL migration runner for Neon PostgreSQL (uses DATABASE_DIRECT_URL)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
MIGRATIONS_DIR = BACKEND_DIR / "migrations"


def load_env() -> None:
    load_dotenv(REPO_ROOT / ".env", override=False)
    load_dotenv(BACKEND_DIR / ".env", override=False)


def main() -> None:
    load_env()
    direct_url = os.getenv("DATABASE_DIRECT_URL") or os.getenv("DATABASE_URL")
    if not direct_url:
        print("ERROR: DATABASE_DIRECT_URL (or DATABASE_URL) is not set.", file=sys.stderr)
        sys.exit(1)

    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not sql_files:
        print(f"No migration files found in {MIGRATIONS_DIR}")
        return

    with psycopg.connect(direct_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version     TEXT PRIMARY KEY,
                    applied_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute("SELECT version FROM schema_migrations")
            applied = {row[0] for row in cur.fetchall()}

            for path in sql_files:
                version = path.name
                if version in applied:
                    print(f"[skip] {version} (already applied)")
                    continue
                print(f"[apply] {version} ...")
                sql = path.read_text(encoding="utf-8")
                cur.execute(sql)
                cur.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (version,),
                )
                print(f"[done] {version}")

        conn.commit()

    print("Migrations complete.")


if __name__ == "__main__":
    main()
