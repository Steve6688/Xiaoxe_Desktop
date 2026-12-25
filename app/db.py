import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
IS_PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
DB_PATH = Path(os.environ.get("WORKBENCH_DB_PATH", Path(__file__).resolve().parent.parent / "data" / "workbench.db"))

if IS_PG:
    import psycopg
    from psycopg.rows import dict_row


class CompatCursor:
    """Thin wrapper so `?` placeholders and `lastrowid` work on both SQLite and PostgreSQL."""

    def __init__(self, cur, is_pg: bool):
        self._cur = cur
        self._is_pg = is_pg
        self.lastrowid = None

    def _adapt_sql(self, sql: str) -> str:
        if not self._is_pg:
            return sql
        return sql.replace("?", "%s")

    def execute(self, sql: str, params=()):
        adapted = self._adapt_sql(sql)
        if self._is_pg:
            stripped = adapted.strip().upper()
            if stripped.startswith("INSERT INTO") and "RETURNING" not in stripped and "APP_SETTINGS" not in stripped:
                self._cur.execute(adapted + " RETURNING id", params)
                row = self._cur.fetchone()
                self.lastrowid = row["id"] if row else None
                return self
            self._cur.execute(adapted, params)
            return self
        else:
            self._cur.execute(adapted, params)
            self.lastrowid = self._cur.lastrowid
            return self

    def executemany(self, sql: str, seq_of_params):
        adapted = self._adapt_sql(sql)
        self._cur.executemany(adapted, seq_of_params)
        return self

    @property
    def rowcount(self):
        return self._cur.rowcount

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self):
        return [dict(r) for r in self._cur.fetchall()]


@contextmanager
def db_cursor():
    if IS_PG:
        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=8)
        try:
            with conn.cursor() as cur:
                yield CompatCursor(cur, True)
            conn.commit()
        finally:
            conn.close()
    else:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        try:
            cur = conn.cursor()
            yield CompatCursor(cur, False)
            conn.commit()
        finally:
            conn.close()


def init_db():
    pk = "SERIAL PRIMARY KEY" if IS_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS urgent_todos (
            id {pk},
            title TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'high',
            is_done INTEGER NOT NULL DEFAULT 0,
            due_date TEXT,
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS after_sales (
            id {pk},
            apartment_name TEXT NOT NULL,
            contact_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            issue TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS customers (
            id {pk},
            category TEXT NOT NULL DEFAULT 'A',
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            apartment_name TEXT NOT NULL,
            project_intro TEXT NOT NULL DEFAULT '',
            follow_up TEXT NOT NULL DEFAULT '',
            unit_count INTEGER NOT NULL DEFAULT 0,
            expected_amount REAL NOT NULL DEFAULT 0,
            expected_deal_date TEXT DEFAULT '',
            is_closed INTEGER NOT NULL DEFAULT 0,
            closed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS approvals (
            id {pk},
            external_id TEXT UNIQUE,
            title TEXT NOT NULL,
            approval_type TEXT NOT NULL DEFAULT '硬件采购V3',
            applicant TEXT NOT NULL DEFAULT '',
            apartment_name TEXT DEFAULT '',
            amount TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            submitted_at TEXT NOT NULL,
            feishu_url TEXT DEFAULT '',
            detail TEXT DEFAULT '',
            is_followed INTEGER NOT NULL DEFAULT 0,
            synced_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS payment_tasks (
            id {pk},
            external_id TEXT UNIQUE,
            customer_name TEXT NOT NULL,
            task_title TEXT NOT NULL,
            amount TEXT DEFAULT '',
            due_date TEXT DEFAULT '',
            expected_pay_date TEXT DEFAULT '',
            assignee TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            feishu_url TEXT DEFAULT '',
            note TEXT DEFAULT '',
            synced_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS tomorrow_notes (
            id {pk},
            content TEXT NOT NULL,
            target_date TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'high',
            note TEXT NOT NULL DEFAULT '',
            is_promoted INTEGER NOT NULL DEFAULT 0,
            is_done INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS follow_up_tasks (
            id {pk},
            customer_id INTEGER NOT NULL,
            customer_name TEXT DEFAULT '',
            apartment_name TEXT DEFAULT '',
            content TEXT NOT NULL,
            target_date TEXT NOT NULL,
            is_synced INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            synced_at TEXT
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_follow_up_due ON follow_up_tasks(is_synced, target_date, id)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS customer_prepayments (
            id {pk},
            apartment_name TEXT NOT NULL,
            apartment_id TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
    ]
    with db_cursor() as cur:
        for stmt in statements:
            cur.execute(stmt)
        # 兼容已有数据库：表已存在时补上新增列（SQLite / PostgreSQL）
        migrations = {
            "customers": [
                ("follow_up", "TEXT NOT NULL DEFAULT ''"),
                ("unit_count", "INTEGER NOT NULL DEFAULT 0"),
                ("expected_amount", "REAL NOT NULL DEFAULT 0"),
                ("expected_deal_date", "TEXT DEFAULT ''"),
            ],
            "payment_tasks": [
                ("expected_pay_date", "TEXT DEFAULT ''"),
            ],
            "tomorrow_notes": [
                ("todo_id", "INTEGER"),
                ("priority", "TEXT NOT NULL DEFAULT 'high'"),
                ("note", "TEXT NOT NULL DEFAULT ''"),
            ],
        }
        for table, columns in migrations.items():
            if IS_PG:
                for col, ddl in columns:
                    cur.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {ddl}")
            else:
                existing_cols = {r["name"] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
                for col, ddl in columns:
                    if col not in existing_cols:
                        cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _count(cur, table: str) -> int:
    row = cur.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
    return row["cnt"] if row else 0


def seed_demo_data():
    """不再自动填充示例假数据，保持全新干净工作台。"""
    pass


def clear_all_data():
    """清空所有业务表数据（用于清理早期测试/示例数据）。"""
    with db_cursor() as cur:
        for tbl in ("urgent_todos", "after_sales", "customers", "approvals", "payment_tasks", "tomorrow_notes", "follow_up_tasks", "customer_prepayments"):
            cur.execute(f"DELETE FROM {tbl}")

