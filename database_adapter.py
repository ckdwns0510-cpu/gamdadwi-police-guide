"""Tiny SQLite/PostgreSQL compatibility layer for the citizen guide.

Offline development keeps SQLite.  Production uses DATABASE_URL for Neon Postgres.
Never put the DATABASE_URL or its password into the Git repository.
"""
from __future__ import annotations
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

PG_ENABLED = bool(os.environ.get("DATABASE_URL"))

class DBConn:
    """A subset of sqlite3.Connection used by the web application."""
    def execute(self, query: str, params=()): ...
    def executescript(self, script: str): ...
    def commit(self): ...
    def rollback(self): ...
    def close(self): ...

class HybridRow(dict):
    """Supports row[0] and row['column'] like sqlite3.Row."""
    def __init__(self, cols, values):
        super().__init__(zip(cols, values))
        self.values_tuple = tuple(values)
    def __getitem__(self, key):
        if isinstance(key, int):
            return self.values_tuple[key]
        return super().__getitem__(key)


def row_factory(cursor):
    cols = [c.name for c in (cursor.description or ())]
    return lambda values: HybridRow(cols, values)


def make_pg_schema(sqlite_schema: str) -> str:
    return sqlite_schema.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")


def to_pg_sql(sql: str) -> str:
    """SQL in this project uses ? placeholders exclusively for parameters."""
    return sql.replace("?", "%s")


class PGCursor:
    def __init__(self, raw, inserted=False):
        self.raw = raw
        self.lastrowid = raw.fetchone()[0] if inserted else None
    def fetchone(self):
        return self.raw.fetchone()
    def fetchall(self):
        return self.raw.fetchall()


class PGConnection(DBConn):
    def __init__(self, conn):
        self.conn = conn
    def execute(self, query, params=()):
        sql = to_pg_sql(query)
        # SQLite exposes lastrowid. On Postgres request the generated id instead.
        inserted = bool(re.match(r"\s*INSERT\s+INTO\s+(?!media_files\b)",sql,re.I)) and "RETURNING" not in sql.upper()
        if inserted:
            sql = sql.rstrip().rstrip(";") + " RETURNING id"
        cursor = self.conn.execute(sql, params)
        return PGCursor(cursor, inserted)
    def executescript(self, script):
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)
    def commit(self): self.conn.commit()
    def rollback(self): self.conn.rollback()
    def close(self): self.conn.close()


def create_db_connection(db_file: Path):
    if PG_ENABLED:
        import psycopg
        url=os.environ["DATABASE_URL"]
        # Neon requires TLS; connection URI should include sslmode=require.
        if not (url.startswith("postgresql://") or url.startswith("postgres://")):
            raise ValueError("DATABASE_URL must be a PostgreSQL connection URI")
        return PGConnection(psycopg.connect(url, row_factory=row_factory, connect_timeout=15))
    if os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"):
        raise RuntimeError("DATABASE_URL is required on Render to prevent permanent data loss")
    conn=sqlite3.connect(db_file, timeout=8)
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=8000")
    return conn
