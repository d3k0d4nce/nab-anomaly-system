from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Dict, Iterator

import psycopg2
from psycopg2 import sql

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "infrastructure" / "schema.sql"


def _conn_kwargs(cfg: Dict[str, Any], dbname: str | None = None) -> Dict[str, Any]:
    db = cfg["database"]
    return {
        "host": db["host"],
        "port": int(db["port"]),
        "dbname": dbname or db["dbname"],
        "user": db["user"],
        "password": db.get("password") or "",
    }


def ensure_database(cfg: Dict[str, Any]) -> None:
    """Create the target database if it does not exist."""
    target = cfg["database"]["dbname"]
    try:
        conn = psycopg2.connect(**_conn_kwargs(cfg))
        conn.close()
        return
    except psycopg2.OperationalError:
        pass

    admin = psycopg2.connect(**_conn_kwargs(cfg, dbname="postgres"))
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target,))
            if cur.fetchone() is None:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target)))
    finally:
        admin.close()


@contextlib.contextmanager
def connect(cfg: Dict[str, Any]) -> Iterator[psycopg2.extensions.connection]:
    conn = psycopg2.connect(**_conn_kwargs(cfg))
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def apply_schema(cfg: Dict[str, Any]) -> None:
    ensure_database(cfg)
    with connect(cfg) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
            # Lightweight migration for databases created before web auth.
            cur.execute("ALTER TABLE duty_engineers ADD COLUMN IF NOT EXISTS login TEXT")
            cur.execute("ALTER TABLE duty_engineers ADD COLUMN IF NOT EXISTS password_hash TEXT")
            cur.execute(
                "ALTER TABLE duty_engineers ADD COLUMN IF NOT EXISTS role TEXT "
                "NOT NULL DEFAULT 'operator'"
            )
            cur.execute(
                "ALTER TABLE duty_engineers ADD COLUMN IF NOT EXISTS is_active BOOLEAN "
                "NOT NULL DEFAULT TRUE"
            )
            cur.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_duty_engineers_login "
                "ON duty_engineers(login)"
            )
            cur.execute(
                "UPDATE duty_engineers SET role = 'operator' "
                "WHERE role IS NULL OR role NOT IN ('operator', 'admin')"
            )
            cur.execute(
                "ALTER TABLE duty_engineers "
                "DROP CONSTRAINT IF EXISTS duty_engineers_role_check"
            )
            cur.execute(
                "ALTER TABLE duty_engineers ADD CONSTRAINT duty_engineers_role_check "
                "CHECK (role IN ('operator', 'admin'))"
            )
            cur.execute(
                "ALTER TABLE duty_engineers "
                "ALTER COLUMN is_on_duty SET DEFAULT FALSE"
            )
            cur.execute("UPDATE duty_engineers SET is_on_duty = FALSE")
            cur.execute(
                "ALTER TABLE alerts "
                "DROP CONSTRAINT IF EXISTS alerts_engineer_id_fkey"
            )
            cur.execute(
                "ALTER TABLE alerts ADD CONSTRAINT alerts_engineer_id_fkey "
                "FOREIGN KEY (engineer_id) REFERENCES duty_engineers(engineer_id) "
                "ON DELETE SET NULL"
            )
            cur.execute(
                "ALTER TABLE check_results ALTER COLUMN engineer_id DROP NOT NULL"
            )
            cur.execute(
                "ALTER TABLE check_results "
                "DROP CONSTRAINT IF EXISTS check_results_engineer_id_fkey"
            )
            cur.execute(
                "ALTER TABLE check_results ADD CONSTRAINT check_results_engineer_id_fkey "
                "FOREIGN KEY (engineer_id) REFERENCES duty_engineers(engineer_id) "
                "ON DELETE SET NULL"
            )
            # Databases created before stage 4 do not accept streamed points.
            cur.execute(
                "ALTER TABLE observations DROP CONSTRAINT IF EXISTS observations_split_check"
            )
            cur.execute(
                "ALTER TABLE observations ADD CONSTRAINT observations_split_check "
                "CHECK (split IN ('train', 'validation', 'test', 'live', 'unknown'))"
            )


def reset_schema(cfg: Dict[str, Any]) -> None:
    ensure_database(cfg)
    with connect(cfg) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DROP TABLE IF EXISTS
                    check_results, log_entries, alerts, decisions,
                    deviation_episodes, detection_params, label_windows,
                    quality_stats, observations, time_series, duty_engineers
                CASCADE;
                """
            )
    apply_schema(cfg)
