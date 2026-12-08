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
        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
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
            is_promoted INTEGER NOT NULL DEFAULT 0,
            is_done INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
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


def _count(cur, table: str) -> int:
    row = cur.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
    return row["cnt"] if row else 0


def seed_demo_data():
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    tomorrow_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    iso_now = now.isoformat(timespec="seconds")

    with db_cursor() as cur:
        if _count(cur, "urgent_todos") == 0:
            cur.executemany(
                "INSERT INTO urgent_todos (title, priority, is_done, due_date, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("上午 10:30 给星辰公寓王总发最终门锁报价单", "high", 0, today_str, "含安装费与三年质保条款", iso_now, iso_now),
                    ("跟进硬件采购 V3 审批（云栖公寓 60 把智能锁）", "high", 0, today_str, "财务审批节点卡住，需提醒审批人", iso_now, iso_now),
                    ("核对悦居公寓 12 月首笔回款凭证", "medium", 0, today_str, "", iso_now, iso_now),
                ],
            )

        if _count(cur, "after_sales") == 0:
            cur.executemany(
                "INSERT INTO after_sales (apartment_name, contact_name, phone, issue, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("云栖青年公寓", "张经理", "13800138001", "3楼东侧走廊网关频繁离线，导致 8 间房门锁无法远程下发密码", "pending", iso_now, iso_now),
                    ("悦居白领公寓", "李店长", "13900139002", "水电表读数同步延迟约 2 小时，希望技术协助排查采集器", "in_progress", iso_now, iso_now),
                ],
            )

        if _count(cur, "customers") == 0:
            cur.executemany(
                "INSERT INTO customers (category, name, phone, apartment_name, project_intro, is_closed, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    ("A", "王总", "13700137003", "星辰国际公寓", "180 间集中式公寓，意向采购 SaaS 系统 + 智能门锁 + 4G 水电表，本周五签合同", 0, iso_now, iso_now),
                    ("A", "陈女士", "13600136004", "栖梧精品民宿", "65 间分散式房源，已确认演示方案，正在走内部用章流程", 0, iso_now, iso_now),
                    ("B", "刘总", "13500135005", "城市之光公寓", "320 间新建项目，预计明年 Q1 装修完，需每月保持跟进硬件选型", 0, iso_now, iso_now),
                    ("B", "周经理", "13400134006", "安家连锁公寓", "现有 110 间，目前用竞品系统明年 3 月到期，重点关注催租自动化", 0, iso_now, iso_now),
                ],
            )

        if _count(cur, "approvals") == 0:
            cur.executemany(
                """INSERT INTO approvals
                   (external_id, title, approval_type, applicant, apartment_name, amount, status, submitted_at, feishu_url, detail, is_followed, synced_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        "FEISHU-APPR-20261206-01",
                        "硬件采购V3 - 云栖青年公寓 60把智能门锁及网关",
                        "硬件采购V3",
                        "我",
                        "云栖青年公寓",
                        "¥28,800",
                        "pending",
                        (now - timedelta(days=2)).strftime("%Y-%m-%d 09:40"),
                        "https://applink.feishu.cn/client/mini_program/open",
                        "当前审批节点：财务总监审批中",
                        0,
                        iso_now,
                    ),
                    (
                        "FEISHU-APPR-20261204-02",
                        "硬件采购V3 - 栖梧民宿 20套智能电表",
                        "硬件采购V3",
                        "我",
                        "栖梧精品民宿",
                        "¥9,600",
                        "pending",
                        (now - timedelta(days=4)).strftime("%Y-%m-%d 15:20"),
                        "https://applink.feishu.cn/client/mini_program/open",
                        "当前审批节点：供应链复核中",
                        0,
                        iso_now,
                    ),
                ],
            )

        if _count(cur, "payment_tasks") == 0:
            cur.executemany(
                """INSERT INTO payment_tasks
                   (external_id, customer_name, task_title, amount, due_date, assignee, status, feishu_url, note, synced_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    ("FEISHU-TASK-001", "悦居白领公寓", "催收 12 月 SaaS 年费尾款", "¥18,000", today_str, "我", "pending", "", "已开票，对方财务承诺本周三打款", iso_now),
                    ("FEISHU-TASK-002", "悦居白领公寓", "催收二期门锁硬件安装费", "¥6,500", tomorrow_str, "我", "pending", "", "验收单已签字", iso_now),
                    ("FEISHU-TASK-003", "云栖青年公寓", "催收首批智能锁预付款 50%", "¥14,400", (now + timedelta(days=2)).strftime("%Y-%m-%d"), "我", "pending", "", "合同已归档", iso_now),
                ],
            )

        if _count(cur, "tomorrow_notes") == 0:
            cur.executemany(
                "INSERT INTO tomorrow_notes (content, target_date, is_promoted, is_done, created_at) VALUES (?, ?, ?, ?, ?)",
                [
                    ("明天一早联系王总确认星辰公寓合同盖章快递单号", tomorrow_str, 0, 0, iso_now),
                    ("反馈云栖公寓张经理：技术排查网关离线的最终结论", today_str, 0, 0, iso_now),
                ],
            )

        cur.execute(
            "INSERT INTO app_settings (key, value) VALUES ('last_approval_sync', ?) ON CONFLICT(key) DO NOTHING",
            (iso_now,),
        )
        cur.execute(
            "INSERT INTO app_settings (key, value) VALUES ('last_payment_sync', ?) ON CONFLICT(key) DO NOTHING",
            (iso_now,),
        )
