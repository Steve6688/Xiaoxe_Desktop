import hashlib
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Union

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, RedirectResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.db import clear_all_data, db_cursor, init_db, seed_demo_data
from app.follow_up import parse_follow_up
from app.reports import deal_report, payment_report

WORKBENCH_PIN = os.environ.get("WORKBENCH_PIN", "8888")
WORKBENCH_API_KEY = os.environ.get("WORKBENCH_API_KEY", "wb_sales_2026_secret")
APP_VERSION = "20261226-1518"

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="Mia的业务工作台 API (iPhone / Mac / WorkBuddy)",
    description=(
        "Mia的个人业务工作台后端接口，支持待办、重点客户售后跟进、A/B类客户管理与成交归档、"
        "待办速记，以及供 WorkBuddy / 开源飞书 MCP 定时推送的「飞书已发起待审批（按审批类别分类）」与「飞书待回款任务」Webhook。"
    ),
    version="1.1.0",
)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup():
    init_db()
    seed_demo_data()
    with db_cursor() as cur:
        _merge_notes(cur)
    sync_due_follow_ups()


def now_iso() -> str:
    # 统一写入北京时间（容器为 UTC），避免页面上的录入/同步时间少 8 小时
    return _beijing_now().isoformat(timespec="seconds")


def today_str() -> str:
    return _beijing_now().strftime("%Y-%m-%d")


def _beijing_now() -> datetime:
    """飞书审批的 submitted_at 是北京时间（无时区字符串）；服务端容器是 UTC，
    7 天窗口必须统一按北京时间计算，否则会差 8 小时。"""
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def _parse_submitted_at(value: str):
    """解析 submitted_at，兼容 '2026-12-25 15:16:38' / ISO / 仅日期等格式。"""
    s = (value or "").strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def verify_auth(
    x_api_key: Optional[str] = Header(default=None),
    x_pin: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
):
    return True


async def notify_feishu_bot(title: str, lines: List[str]):
    with db_cursor() as cur:
        row = cur.execute("SELECT value FROM app_settings WHERE key = 'feishu_bot_webhook'").fetchone()
    if not row or not row["value"].strip():
        return
    webhook_url = row["value"].strip()
    text = f"【销售工作台】{title}\n" + "\n".join(lines)
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(webhook_url, json={"msg_type": "text", "content": {"text": text}})
    except Exception:
        pass


# ==================== Schemas ====================


class AuthCheck(BaseModel):
    pin: str


class TodoCreate(BaseModel):
    title: str = Field("", description="待办事项内容")
    priority: str = Field("high", description="优先级: high / medium / low")
    due_date: Optional[str] = Field(None, description="截止日期 YYYY-MM-DD")
    note: str = Field("", description="备注")


class TodoUpdate(BaseModel):
    title: Optional[str] = None
    priority: Optional[str] = None
    is_done: Optional[bool] = None
    due_date: Optional[str] = None
    note: Optional[str] = None


class AfterSaleCreate(BaseModel):
    apartment_name: str = Field("", description="公寓名称")
    contact_name: str = Field("", description="负责人姓名")
    phone: str = Field("", description="联系电话")
    issue: str = Field("", description="售后具体问题")
    status: str = Field("pending", description="状态: pending / in_progress / resolved")


class AfterSaleUpdate(BaseModel):
    apartment_name: Optional[str] = None
    contact_name: Optional[str] = None
    phone: Optional[str] = None
    issue: Optional[str] = None
    status: Optional[str] = None


class CustomerCreate(BaseModel):
    category: str = Field("A", description="客户分类: A 或 B")
    name: str = Field("", description="客户姓名")
    phone: str = Field("", description="联系电话")
    apartment_name: str = Field("", description="公寓名称")
    project_intro: str = Field("", description="项目介绍")
    follow_up: str = Field("", description="待跟进事项")
    unit_count: int = Field(0, description="套数")
    expected_amount: float = Field(0, description="预计成交金额（元）")
    expected_deal_date: str = Field("", description="预计成交时间 YYYY-MM-DD，可只填 YYYY-MM")


class CustomerUpdate(BaseModel):
    category: Optional[str] = None
    name: Optional[str] = None
    phone: Optional[str] = None
    apartment_name: Optional[str] = None
    project_intro: Optional[str] = None
    follow_up: Optional[str] = None
    unit_count: Optional[int] = None
    expected_amount: Optional[float] = None
    expected_deal_date: Optional[str] = None
    is_closed: Optional[bool] = None


class PrepaymentCreate(BaseModel):
    apartment_name: str = Field(..., description="公寓名称")
    apartment_id: str = Field(..., description="公寓 ID")
    amount: float = Field(..., description="预存金额（元）")
    note: str = Field("", description="备注")


class PrepaymentUpdate(BaseModel):
    apartment_name: Optional[str] = None
    apartment_id: Optional[str] = None
    amount: Optional[float] = None
    note: Optional[str] = None


class ApprovalPushItem(BaseModel):
    external_id: str = Field(..., description="飞书审批实例唯一ID（用于去重更新）")
    title: str = Field(..., description="审批标题，如：硬件采购V3 - XX公寓")
    approval_type: str = Field("硬件采购V3", description="审批类型")
    applicant: str = Field("", description="发起人")
    apartment_name: str = Field("", description="关联公寓名称")
    amount: str = Field("", description="采购金额")
    status: str = Field("pending", description="审批状态: pending / approved / rejected")
    submitted_at: str = Field(..., description="发起时间，如 2026-12-08 10:00")
    feishu_url: str = Field("", description="飞书审批跳转链接")
    detail: str = Field("", description="当前审批节点或补充说明")


class ApprovalPushPayload(BaseModel):
    items: List[ApprovalPushItem] = Field(..., description="近7天仍在审批中的硬件采购V3审批列表")
    replace_pending: bool = Field(
        False,
        description="为 true 时，将本次未包含的旧 pending 审批自动标记为 approved（适合每日10点全量同步）",
    )


class ApprovalUpdate(BaseModel):
    status: Optional[str] = None
    is_followed: Optional[bool] = None
    detail: Optional[str] = None


class PaymentTaskPushItem(BaseModel):
    external_id: str = Field(..., description="飞书任务唯一ID（用于去重更新）")
    customer_name: str = Field(..., description="客户名称（前端按此维度聚合展示）")
    task_title: str = Field(..., description="待回款任务标题")
    amount: str = Field("", description="待回款金额")
    due_date: str = Field("", description="计划回款/截止日期")
    expected_pay_date: str = Field("", description="预计回款时间 YYYY-MM-DD，可只填 YYYY-MM")
    assignee: str = Field("", description="负责人")
    status: str = Field("pending", description="状态: pending / paid")
    feishu_url: str = Field("", description="飞书任务链接")
    note: str = Field("", description="备注说明")


class PaymentTaskPushPayload(BaseModel):
    items: List[PaymentTaskPushItem] = Field(..., description="飞书待回款任务列表")
    replace_pending: bool = Field(
        False,
        description="为 true 时，将本次未包含的旧 pending 任务自动标记为 paid",
    )


class PaymentTaskUpdate(BaseModel):
    status: Optional[str] = None
    note: Optional[str] = None
    expected_pay_date: Optional[str] = None


class TomorrowNoteCreate(BaseModel):
    content: str = Field("", description="待办内容")
    target_date: Optional[str] = Field(None, description="提醒日期 YYYY-MM-DD，默认今天")
    priority: str = Field("high", description="优先级: high / medium / low")
    note: str = Field("", description="备注")


class TomorrowNoteUpdate(BaseModel):
    content: Optional[str] = None
    target_date: Optional[str] = None
    priority: Optional[str] = None
    note: Optional[str] = None
    is_done: Optional[bool] = None


class SettingsUpdate(BaseModel):
    feishu_bot_webhook: Optional[str] = Field(None, description="可选：飞书群机器人 Webhook 地址")


# ==================== Auth & Health ====================


@app.get("/api/widget", tags=["系统"])
def get_widget_data():
    """专为 iPhone Scriptable 桌面小组件提供的超轻量数据接口"""
    today = today_str()
    with db_cursor() as cur:
        todos = [dict(r) for r in cur.execute("SELECT id, title, priority FROM urgent_todos WHERE is_done=0 ORDER BY CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, id DESC LIMIT 15").fetchall()]
        urgent_cnt = cur.execute("SELECT COUNT(*) AS c FROM urgent_todos WHERE is_done=0").fetchone()["c"]
        after_cnt = cur.execute("SELECT COUNT(*) AS c FROM after_sales WHERE status != 'resolved'").fetchone()["c"]
        cust_a_cnt = cur.execute("SELECT COUNT(*) AS c FROM customers WHERE category='A' AND is_closed=0").fetchone()["c"]
        appr_cnt = cur.execute("SELECT COUNT(*) AS c FROM approvals WHERE status='pending'").fetchone()["c"]
        pay_cnt = cur.execute("SELECT COUNT(*) AS c FROM payment_tasks WHERE status='pending'").fetchone()["c"]
        top_payments = [dict(r) for r in cur.execute("SELECT customer_name, task_title, amount FROM payment_tasks WHERE status='pending' ORDER BY due_date ASC, id DESC LIMIT 3").fetchall()]
        top_approvals = [dict(r) for r in cur.execute("SELECT title, approval_type FROM approvals WHERE status='pending' ORDER BY submitted_at DESC, id DESC LIMIT 3").fetchall()]
    return {
        "title": "Mia的业务工作台",
        "today": today,
        "counts": {
            "urgent": urgent_cnt,
            "approvals": appr_cnt,
            "payments": pay_cnt,
            "customers_a": cust_a_cnt,
            "after_sales": after_cnt,
            "due_notes": 0,
        },
        "top_todos": [t["title"] for t in todos[:15]],
        "top_todo_items": [{"id": t["id"], "title": t["title"], "priority": t["priority"]} for t in todos[:15]],
        "top_approvals": top_approvals[:2],
        "top_payments": top_payments[:2],
        "url": "https://xiaoxedesktop-production.up.railway.app/",
    }


@app.get("/api/widget/complete/{todo_id}", tags=["系统"])
def widget_complete_todo(todo_id: int):
    """供 iPhone 桌面小组件点击某条待办的勾选框时一键标记完成"""
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute("UPDATE urgent_todos SET is_done = 1, updated_at = ? WHERE id = ?", (ts, todo_id))
    return RedirectResponse(url="/?checked=" + str(todo_id), status_code=302)


@app.get("/api/health", tags=["系统"])
def health(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok", "version": APP_VERSION, "shell": SHELL_ID, "time": now_iso()}


@app.post("/api/auth/verify", tags=["系统"])
def verify_pin(body: AuthCheck):
    if body.pin == WORKBENCH_PIN:
        return {"ok": True}
    raise HTTPException(status_code=401, detail="PIN 码错误")


# ==================== 客户待跟进事项 → 待办 ====================


def refresh_follow_up_tasks(customer_id: int, follow_up_text: str):
    """客户待跟进事项变更时重算提醒；已生成待办的记录保留，避免重复生成。"""
    parsed = []
    for line in (follow_up_text or "").splitlines():
        result = parse_follow_up(line)
        if result:
            parsed.append(result)
    with db_cursor() as cur:
        cur.execute("DELETE FROM follow_up_tasks WHERE customer_id = ? AND is_synced = 0", (customer_id,))
        row = cur.execute("SELECT name, apartment_name FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if not row:
            return
        ts = now_iso()
        for target_date, content in parsed:
            cur.execute(
                "INSERT INTO follow_up_tasks (customer_id, customer_name, apartment_name, content, target_date, is_synced, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
                (customer_id, row["name"] or "", row["apartment_name"] or "", content, target_date, ts),
            )


def sync_due_follow_ups() -> int:
    """把到期的客户待跟进事项转成待办，每条只生成一次。"""
    today = today_str()
    with db_cursor() as cur:
        return _sync_due(cur, today)


def _sync_due(cur, today):
    synced = 0
    due = cur.execute(
        "SELECT * FROM follow_up_tasks WHERE is_synced = 0 AND target_date <= ? ORDER BY target_date, id",
        (today,),
    ).fetchall()
    ts = now_iso()
    for item in due:
        # Claim in the same transaction as the insert, including concurrent mobile refreshes.
        cur.execute("UPDATE follow_up_tasks SET is_synced = 1, synced_at = ? WHERE id = ? AND is_synced = 0", (ts, item["id"]))
        if not cur.rowcount:
            continue
        synced += 1
        title = f"【客户跟进】{item['customer_name'] or '客户'}：{item['content']}"
        note = f"来源：客户待跟进事项 · {item['apartment_name'] or '未填公寓'} · 原定 {item['target_date']}"
        cur.execute(
            "INSERT INTO urgent_todos (title, priority, is_done, due_date, note, created_at, updated_at) VALUES (?, 'medium', 0, ?, ?, ?, ?)",
            (title, item["target_date"], note, ts, ts),
        )
    return synced


# ==================== Dashboard ====================


@app.get("/api/dashboard", tags=["总览"], dependencies=[Depends(verify_auth)])
def get_dashboard(if_none_match: Optional[str] = Header(default=None)):
    response = JSONResponse(_dashboard_data())
    tag = 'W/"' + hashlib.sha256(response.body).hexdigest() + '"'
    headers = {"ETag": tag, "Cache-Control": "private, no-store", "X-Workbench-Shell": SHELL_ID}
    if if_none_match == tag:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response


def _dashboard_data():
    today = today_str()
    with db_cursor() as cur:
        _sync_due(cur, today)
        _merge_notes(cur)
        todos = [dict(r) for r in cur.execute("SELECT * FROM urgent_todos ORDER BY is_done ASC, CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, id DESC").fetchall()]
        after_sales = [dict(r) for r in cur.execute("SELECT * FROM after_sales ORDER BY CASE status WHEN 'pending' THEN 1 WHEN 'in_progress' THEN 2 ELSE 3 END, id DESC").fetchall()]
        active = cur.execute("SELECT * FROM customers WHERE is_closed=0 ORDER BY id DESC").fetchall()
        customers_a = [r for r in active if r["category"] == "A"]
        customers_b = [r for r in active if r["category"] == "B"]
        customers_closed = [dict(r) for r in cur.execute("SELECT * FROM customers WHERE is_closed=1 ORDER BY closed_at DESC, id DESC").fetchall()]
        prepayments = [dict(r) for r in cur.execute("SELECT * FROM customer_prepayments ORDER BY id DESC").fetchall()]
        # 工作台只呈现「进行中」的事项：已结束审批 / 已回款任务一律不下发（数据仍保留在库里）
        approvals = [dict(r) for r in cur.execute("SELECT * FROM approvals WHERE status = 'pending' ORDER BY submitted_at DESC, id DESC").fetchall()]
        payment_tasks = [dict(r) for r in cur.execute("SELECT * FROM payment_tasks WHERE status != 'paid' ORDER BY due_date ASC, id DESC").fetchall()]
        settings = {r["key"]: r["value"] for r in cur.execute("SELECT key, value FROM app_settings").fetchall()}

    # Group approvals by approval_type (飞书审批类别)
    appr_map = defaultdict(list)
    for a in approvals:
        cat = (a.get("approval_type") or "未分类审批").strip() or "未分类审批"
        appr_map[cat].append(a)
    approval_groups = [
        {
            "approval_type": cat,
            "pending_count": sum(1 for x in items if x["status"] == "pending"),
            "total_count": len(items),
            "items": items,
        }
        for cat, items in appr_map.items()
    ]
    approval_groups.sort(key=lambda g: (-g["pending_count"], g["approval_type"]))

    # Group payment tasks by customer_name
    grouped_map = defaultdict(list)
    for t in payment_tasks:
        grouped_map[t["customer_name"]].append(t)
    payment_groups = [
        {
            "customer_name": cname,
            "pending_count": sum(1 for x in tasks if x["status"] == "pending"),
            "total_count": len(tasks),
            "tasks": tasks,
        }
        for cname, tasks in grouped_map.items()
    ]
    payment_groups.sort(key=lambda g: (-g["pending_count"], g["customer_name"]))

    deal_data = deal_report(rows=active)
    payment_data = payment_report(rows=[r for r in payment_tasks if r["status"] != "paid"])

    return {
        "app_version": APP_VERSION,
        "today": today,
        "summary": {
            "urgent_pending": sum(1 for x in todos if not x["is_done"]),
            "after_sales_open": sum(1 for x in after_sales if x["status"] != "resolved"),
            "customers_a": len(customers_a),
            "customers_b": len(customers_b),
            "customers_closed": len(customers_closed),
            "prepayments_count": len(prepayments),
            "prepayments_total": round(sum(float(x.get("amount") or 0) for x in prepayments), 2),
            "approvals_pending": sum(1 for x in approvals if x["status"] == "pending"),
            "payments_pending": sum(1 for x in payment_tasks if x["status"] == "pending"),
            "due_notes_count": 0,
            "expected_deal_amount": deal_data["current_month_amount"],
            "expected_deal_overdue": deal_data["overdue_amount"],
            "expected_payment_amount": payment_data["current_month_amount"],
            "expected_payment_overdue": payment_data["overdue_amount"],
        },
        "todos": todos,
        "after_sales": after_sales,
        "customers_a": customers_a,
        "customers_b": customers_b,
        "customers_closed": customers_closed,
        "prepayments": prepayments,
        "approvals": approvals,
        "approval_groups": approval_groups,
        "payment_tasks": payment_tasks,
        "payment_groups": payment_groups,
        "tomorrow_notes": [],  # Legacy clients still read these fields.
        "due_notes": [],
        "report_summary": {
            "deal": {
                "current_month_amount": deal_data["current_month_amount"],
                "next_month_amount": deal_data["next_month_amount"],
                "overdue_amount": deal_data["overdue_amount"],
                "trend": deal_data["trend"],
            },
            "payment": {
                "current_month_amount": payment_data["current_month_amount"],
                "next_month_amount": payment_data["next_month_amount"],
                "overdue_amount": payment_data["overdue_amount"],
                "trend": payment_data["trend"],
            },
        },
        "sync_info": {
            "last_approval_sync": settings.get("last_approval_sync", ""),
            "last_payment_sync": settings.get("last_payment_sync", ""),
            "feishu_bot_webhook": settings.get("feishu_bot_webhook", ""),
        },
    }


# ==================== 1. 待办 ====================


@app.get("/api/todos", tags=["1.待办"], dependencies=[Depends(verify_auth)])
def list_todos():
    with db_cursor() as cur:
        return [dict(r) for r in cur.execute("SELECT * FROM urgent_todos ORDER BY is_done ASC, id DESC").fetchall()]


@app.post("/api/todos", tags=["1.待办"], dependencies=[Depends(verify_auth)])
def create_todo(body: TodoCreate):
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO urgent_todos (title, priority, is_done, due_date, note, created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?, ?)",
            (body.title.strip(), body.priority, body.due_date or today_str(), body.note.strip(), ts, ts),
        )
        row = cur.execute("SELECT * FROM urgent_todos WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.patch("/api/todos/{todo_id}", tags=["1.待办"], dependencies=[Depends(verify_auth)])
def update_todo(todo_id: int, body: TodoUpdate):
    fields = {}
    if body.title is not None:
        fields["title"] = body.title.strip()
    if body.priority is not None:
        fields["priority"] = body.priority
    if body.is_done is not None:
        fields["is_done"] = 1 if body.is_done else 0
    if body.due_date is not None:
        fields["due_date"] = body.due_date
    if body.note is not None:
        fields["note"] = body.note.strip()
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE urgent_todos SET {sets} WHERE id = ?", (*fields.values(), todo_id))
        row = cur.execute("SELECT * FROM urgent_todos WHERE id = ?", (todo_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="待办不存在")
    return dict(row)


@app.delete("/api/todos/{todo_id}", tags=["1.待办"], dependencies=[Depends(verify_auth)])
def delete_todo(todo_id: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM tomorrow_notes WHERE todo_id = ?", (todo_id,))
        cur.execute("DELETE FROM urgent_todos WHERE id = ?", (todo_id,))
    return {"ok": True}


# ==================== 2. 重点客户售后跟进 ====================


@app.get("/api/after-sales", tags=["2.重点客户售后跟进"], dependencies=[Depends(verify_auth)])
def list_after_sales():
    with db_cursor() as cur:
        return [dict(r) for r in cur.execute("SELECT * FROM after_sales ORDER BY id DESC").fetchall()]


@app.post("/api/after-sales", tags=["2.重点客户售后跟进"], dependencies=[Depends(verify_auth)])
def create_after_sale(body: AfterSaleCreate):
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO after_sales (apartment_name, contact_name, phone, issue, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (body.apartment_name.strip(), body.contact_name.strip(), body.phone.strip(), body.issue.strip(), body.status, ts, ts),
        )
        row = cur.execute("SELECT * FROM after_sales WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.patch("/api/after-sales/{item_id}", tags=["2.重点客户售后跟进"], dependencies=[Depends(verify_auth)])
def update_after_sale(item_id: int, body: AfterSaleUpdate):
    fields = {}
    for k in ("apartment_name", "contact_name", "phone", "issue", "status"):
        val = getattr(body, k)
        if val is not None:
            fields[k] = val.strip() if isinstance(val, str) else val
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE after_sales SET {sets} WHERE id = ?", (*fields.values(), item_id))
        row = cur.execute("SELECT * FROM after_sales WHERE id = ?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="售后记录不存在")
    return dict(row)


@app.delete("/api/after-sales/{item_id}", tags=["2.重点客户售后跟进"], dependencies=[Depends(verify_auth)])
def delete_after_sale(item_id: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM after_sales WHERE id = ?", (item_id,))
    return {"ok": True}


# ==================== 3 & 4. A类/B类客户管理 ====================


@app.get("/api/customers", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def list_customers(category: Optional[str] = Query(None, description="A / B"), include_closed: bool = False):
    query = "SELECT * FROM customers WHERE 1=1"
    params = []
    if category in ("A", "B"):
        query += " AND category = ?"
        params.append(category)
    if not include_closed:
        query += " AND is_closed = 0"
    query += " ORDER BY id DESC"
    with db_cursor() as cur:
        return [dict(r) for r in cur.execute(query, params).fetchall()]


@app.post("/api/customers", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def create_customer(body: CustomerCreate):
    cat = body.category.upper()
    if cat not in ("A", "B"):
        raise HTTPException(status_code=400, detail="category 必须为 A 或 B")
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO customers (category, name, phone, apartment_name, project_intro, follow_up, unit_count, expected_amount, expected_deal_date, is_closed, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (
                cat,
                body.name.strip(),
                body.phone.strip(),
                body.apartment_name.strip(),
                body.project_intro.strip(),
                body.follow_up.strip(),
                max(0, int(body.unit_count or 0)),
                max(0.0, float(body.expected_amount or 0)),
                (body.expected_deal_date or "").strip(),
                ts,
                ts,
            ),
        )
        customer_id = cur.lastrowid
        row = cur.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    refresh_follow_up_tasks(customer_id, body.follow_up)
    return dict(row)


@app.patch("/api/customers/{cid}", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def update_customer(cid: int, body: CustomerUpdate):
    fields = {}
    for k in ("category", "name", "phone", "apartment_name", "project_intro", "follow_up", "expected_deal_date"):
        val = getattr(body, k)
        if val is not None:
            fields[k] = val.strip().upper() if k == "category" else val.strip()
    if body.unit_count is not None:
        fields["unit_count"] = max(0, int(body.unit_count))
    if body.expected_amount is not None:
        fields["expected_amount"] = max(0.0, float(body.expected_amount))
    if body.is_closed is not None:
        fields["is_closed"] = 1 if body.is_closed else 0
        fields["closed_at"] = now_iso() if body.is_closed else None
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE customers SET {sets} WHERE id = ?", (*fields.values(), cid))
        row = cur.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="客户不存在")
    if "follow_up" in fields:
        refresh_follow_up_tasks(cid, fields["follow_up"])
    return dict(row)


@app.post("/api/customers/{cid}/close", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def close_customer(cid: int):
    """A类客户勾选成交 -> 移出A类列表并归档"""
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute("UPDATE customers SET is_closed = 1, closed_at = ?, updated_at = ? WHERE id = ?", (ts, ts, cid))
        row = cur.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="客户不存在")
    return dict(row)


@app.post("/api/customers/{cid}/reopen", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def reopen_customer(cid: int):
    """将已成交归档客户恢复到 A 类列表"""
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute("UPDATE customers SET is_closed = 0, closed_at = NULL, updated_at = ? WHERE id = ?", (ts, cid))
        row = cur.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="客户不存在")
    return dict(row)


@app.post("/api/customers/{cid}/upgrade", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def upgrade_customer_to_a(cid: int):
    """B类客户一键升级为A类近期可成交客户"""
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute("UPDATE customers SET category = 'A', updated_at = ? WHERE id = ?", (ts, cid))
        row = cur.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="客户不存在")
    return dict(row)


@app.delete("/api/customers/{cid}", tags=["3&4.A/B类客户"], dependencies=[Depends(verify_auth)])
def delete_customer(cid: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM customers WHERE id = ?", (cid,))
        cur.execute("DELETE FROM follow_up_tasks WHERE customer_id = ?", (cid,))
    return {"ok": True}


# ==================== 3.5 客户预存 ====================


@app.get("/api/prepayments", tags=["3.5.客户预存"], dependencies=[Depends(verify_auth)])
def list_prepayments():
    with db_cursor() as cur:
        return [dict(r) for r in cur.execute("SELECT * FROM customer_prepayments ORDER BY id DESC").fetchall()]


@app.post("/api/prepayments", tags=["3.5.客户预存"], dependencies=[Depends(verify_auth)])
def create_prepayment(body: PrepaymentCreate):
    apt_name = (body.apartment_name or "").strip()
    apt_id = (body.apartment_id or "").strip()
    if not apt_name:
        raise HTTPException(status_code=400, detail="请填写公寓名称")
    if not apt_id:
        raise HTTPException(status_code=400, detail="请填写公寓 ID")
    amount = float(body.amount or 0)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="预存金额必须大于 0")
    ts = now_iso()
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO customer_prepayments (apartment_name, apartment_id, amount, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (apt_name, apt_id, round(amount, 2), (body.note or "").strip(), ts, ts),
        )
        row = cur.execute("SELECT * FROM customer_prepayments WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.patch("/api/prepayments/{pid}", tags=["3.5.客户预存"], dependencies=[Depends(verify_auth)])
def update_prepayment(pid: int, body: PrepaymentUpdate):
    fields = {}
    for k in ("apartment_name", "apartment_id", "note"):
        val = getattr(body, k)
        if val is not None:
            fields[k] = val.strip()
    if fields.get("apartment_name") == "":
        raise HTTPException(status_code=400, detail="请填写公寓名称")
    if fields.get("apartment_id") == "":
        raise HTTPException(status_code=400, detail="请填写公寓 ID")
    if body.amount is not None:
        amount = float(body.amount)
        if amount <= 0:
            raise HTTPException(status_code=400, detail="预存金额必须大于 0")
        fields["amount"] = round(amount, 2)
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE customer_prepayments SET {sets} WHERE id = ?", (*fields.values(), pid))
        row = cur.execute("SELECT * FROM customer_prepayments WHERE id = ?", (pid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="预存记录不存在")
    return dict(row)


@app.delete("/api/prepayments/{pid}", tags=["3.5.客户预存"], dependencies=[Depends(verify_auth)])
def delete_prepayment(pid: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM customer_prepayments WHERE id = ?", (pid,))
    return {"ok": True}


# ==================== 5. 硬件采购待处理审批推送 (WorkBuddy / 飞书) ====================


@app.get("/api/approvals", tags=["5.硬件采购V3审批推送"], dependencies=[Depends(verify_auth)])
def list_approvals(status: Optional[str] = None):
    with db_cursor() as cur:
        if status:
            rows = cur.execute("SELECT * FROM approvals WHERE status = ? ORDER BY submitted_at DESC, id DESC", (status,)).fetchall()
        else:
            rows = cur.execute("SELECT * FROM approvals ORDER BY CASE status WHEN 'pending' THEN 1 ELSE 2 END, submitted_at DESC, id DESC").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/webhooks/feishu/approvals", tags=["5.硬件采购V3审批推送"], dependencies=[Depends(verify_auth)])
async def push_feishu_approvals(payload: Union[ApprovalPushPayload, ApprovalPushItem]):
    """
    供 WorkBuddy（或开源飞书 MCP）每日 10:00 定时调用：
    只接收近 7 天内发起、且仍在审批中的申请（支持批量或单条）。
    发起超过 7 天仍标 pending 的，无论本次推送还是库里存量，一律过滤掉。
    """
    if isinstance(payload, ApprovalPushItem):
        items = [payload]
        replace_pending = False
    else:
        items = payload.items
        replace_pending = payload.replace_pending

    # 兜底过滤：即使上游同步脚本漏筛，也不让 7 天外发起的未审批单进入工作台。
    cutoff = _beijing_now() - timedelta(days=7)
    accepted, filtered_out = [], []
    for item in items:
        started = _parse_submitted_at(item.submitted_at)
        if started and item.status == "pending" and started < cutoff:
            filtered_out.append({"external_id": item.external_id, "submitted_at": item.submitted_at})
        else:
            accepted.append(item)
    items = accepted

    ts = now_iso()
    upserted = 0
    incoming_ids = []

    with db_cursor() as cur:
        for item in items:
            incoming_ids.append(item.external_id)
            cur.execute(
                """
                INSERT INTO approvals
                    (external_id, title, approval_type, applicant, apartment_name, amount, status, submitted_at, feishu_url, detail, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(external_id) DO UPDATE SET
                    title=excluded.title,
                    approval_type=excluded.approval_type,
                    applicant=excluded.applicant,
                    apartment_name=excluded.apartment_name,
                    amount=excluded.amount,
                    status=excluded.status,
                    submitted_at=excluded.submitted_at,
                    feishu_url=excluded.feishu_url,
                    detail=excluded.detail,
                    synced_at=excluded.synced_at
                """,
                (
                    item.external_id,
                    item.title,
                    item.approval_type,
                    item.applicant,
                    item.apartment_name,
                    item.amount,
                    item.status,
                    item.submitted_at,
                    item.feishu_url,
                    item.detail,
                    ts,
                ),
            )
            upserted += 1

        # 存量兜底：库里遗留的、发起超过 7 天仍为 pending 的记录标记为已结束。
        expired_marked = []
        for row in cur.execute(
            "SELECT id, external_id, submitted_at FROM approvals WHERE status = 'pending'"
        ).fetchall():
            started = _parse_submitted_at(row["submitted_at"])
            if started and started < cutoff:
                cur.execute("UPDATE approvals SET status = 'approved', synced_at = ? WHERE id = ?", (ts, row["id"]))
                expired_marked.append(row["external_id"])

        if replace_pending and incoming_ids:
            placeholders = ",".join("?" for _ in incoming_ids)
            cur.execute(
                f"UPDATE approvals SET status = 'approved', synced_at = ? WHERE status = 'pending' AND external_id NOT IN ({placeholders})",
                (ts, *incoming_ids),
            )

        cur.execute(
            "INSERT INTO app_settings (key, value) VALUES ('last_approval_sync', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ts,),
        )

    if items:
        lines = [f"- {i.title} ({i.amount or '无金额'}) | {i.detail or '审批中'}" for i in items[:5]]
        await notify_feishu_bot(f"收到 {len(items)} 条近 7 天待处理审批", lines)

    return {
        "ok": True,
        "synced_count": upserted,
        "filtered_out": len(filtered_out),
        "expired_marked": len(expired_marked),
        "synced_at": ts,
    }


@app.patch("/api/approvals/{aid}", tags=["5.硬件采购V3审批推送"], dependencies=[Depends(verify_auth)])
def update_approval(aid: int, body: ApprovalUpdate):
    fields = {}
    if body.status is not None:
        fields["status"] = body.status
    if body.is_followed is not None:
        fields["is_followed"] = 1 if body.is_followed else 0
    if body.detail is not None:
        fields["detail"] = body.detail
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE approvals SET {sets} WHERE id = ?", (*fields.values(), aid))
        row = cur.execute("SELECT * FROM approvals WHERE id = ?", (aid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    return dict(row)


@app.delete("/api/approvals/{aid}", tags=["5.硬件采购V3审批推送"], dependencies=[Depends(verify_auth)])
def delete_approval(aid: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM approvals WHERE id = ?", (aid,))
    return {"ok": True}


# ==================== 6. 待回款客户任务推送 (WorkBuddy / 飞书) ====================


@app.get("/api/payment-tasks", tags=["6.待回款客户任务推送"], dependencies=[Depends(verify_auth)])
def list_payment_tasks():
    with db_cursor() as cur:
        tasks = [dict(r) for r in cur.execute("SELECT * FROM payment_tasks ORDER BY CASE status WHEN 'pending' THEN 1 ELSE 2 END, due_date ASC, id DESC").fetchall()]
    grouped = defaultdict(list)
    for t in tasks:
        grouped[t["customer_name"]].append(t)
    groups = [
        {
            "customer_name": k,
            "pending_count": sum(1 for x in v if x["status"] == "pending"),
            "tasks": v,
        }
        for k, v in grouped.items()
    ]
    return {"tasks": tasks, "groups": groups}


@app.post("/api/webhooks/feishu/payment-tasks", tags=["6.待回款客户任务推送"], dependencies=[Depends(verify_auth)])
async def push_feishu_payment_tasks(payload: Union[PaymentTaskPushPayload, PaymentTaskPushItem]):
    """
    供 WorkBuddy（或开源飞书 MCP）每日调用：
    推送飞书任务中公司分配的待回款任务，工作台自动按「客户名称」维度聚合展示。
    """
    if isinstance(payload, PaymentTaskPushItem):
        items = [payload]
        replace_pending = False
    else:
        items = payload.items
        replace_pending = payload.replace_pending

    ts = now_iso()
    upserted = 0
    incoming_ids = []

    with db_cursor() as cur:
        for item in items:
            incoming_ids.append(item.external_id)
            cur.execute(
                """
                INSERT INTO payment_tasks
                    (external_id, customer_name, task_title, amount, due_date, expected_pay_date, assignee, status, feishu_url, note, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(external_id) DO UPDATE SET
                    customer_name=excluded.customer_name,
                    task_title=excluded.task_title,
                    amount=excluded.amount,
                    due_date=excluded.due_date,
                    expected_pay_date=CASE
                        WHEN excluded.expected_pay_date IS NULL OR excluded.expected_pay_date = ''
                        THEN payment_tasks.expected_pay_date
                        ELSE excluded.expected_pay_date
                    END,
                    assignee=excluded.assignee,
                    status=excluded.status,
                    feishu_url=excluded.feishu_url,
                    note=excluded.note,
                    synced_at=excluded.synced_at
                """,
                (
                    item.external_id,
                    item.customer_name.strip(),
                    item.task_title.strip(),
                    item.amount,
                    item.due_date,
                    (item.expected_pay_date or "").strip(),
                    item.assignee,
                    item.status,
                    item.feishu_url,
                    item.note,
                    ts,
                ),
            )
            upserted += 1

        if replace_pending and incoming_ids:
            placeholders = ",".join("?" for _ in incoming_ids)
            cur.execute(
                f"UPDATE payment_tasks SET status = 'paid', synced_at = ? WHERE status = 'pending' AND external_id NOT IN ({placeholders})",
                (ts, *incoming_ids),
            )

        cur.execute(
            "INSERT INTO app_settings (key, value) VALUES ('last_payment_sync', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ts,),
        )

    if items:
        lines = [f"- 【{i.customer_name}】{i.task_title} ({i.amount or '待确认'})" for i in items[:5]]
        await notify_feishu_bot(f"更新 {len(items)} 条待回款客户任务", lines)

    return {"ok": True, "synced_count": upserted, "synced_at": ts}


@app.patch("/api/payment-tasks/{tid}", tags=["6.待回款客户任务推送"], dependencies=[Depends(verify_auth)])
def update_payment_task(tid: int, body: PaymentTaskUpdate):
    fields = {}
    if body.status is not None:
        fields["status"] = body.status
    if body.note is not None:
        fields["note"] = body.note
    if body.expected_pay_date is not None:
        fields["expected_pay_date"] = body.expected_pay_date.strip()
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE payment_tasks SET {sets} WHERE id = ?", (*fields.values(), tid))
        row = cur.execute("SELECT * FROM payment_tasks WHERE id = ?", (tid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="回款任务不存在")
    return dict(row)


@app.delete("/api/payment-tasks/{tid}", tags=["6.待回款客户任务推送"], dependencies=[Depends(verify_auth)])
def delete_payment_task(tid: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM payment_tasks WHERE id = ?", (tid,))
    return {"ok": True}


# ==================== 8. 数据报表 ====================


@app.get("/api/reports/deals", tags=["8.数据报表"], dependencies=[Depends(verify_auth)])
def get_deal_report(
    view: str = Query("all", description="all / month / year"),
    year: Optional[str] = Query(None, description="筛选年份，如 2026"),
    month: Optional[str] = Query(None, description="筛选月份 1-12（view=month 时生效）"),
):
    """未成交客户数据报表台账：A/B 类客户套数、金额、预计成交时间。"""
    return deal_report(view=view, year=year, month=month)


@app.get("/api/reports/payments", tags=["8.数据报表"], dependencies=[Depends(verify_auth)])
def get_payment_report(
    view: str = Query("all", description="all / month / year"),
    year: Optional[str] = Query(None, description="筛选年份，如 2026"),
    month: Optional[str] = Query(None, description="筛选月份 1-12（view=month 时生效）"),
):
    """已成交客户回款数据报表台账：按客户汇总未回款总额与预计回款时间。"""
    return payment_report(view=view, year=year, month=month)


# Legacy note clients share the same tasks as the dashboard and widget.
def _merge_notes(cur):
    # An old instance may still accept notes during a rolling deployment.
    rows = cur.execute("SELECT id FROM tomorrow_notes WHERE is_promoted = 0 ORDER BY id").fetchall()
    for row in rows:
        _link_note(cur, row["id"])


def _link_note(cur, nid):
    # Claim and insert in one transaction so multiple workers cannot duplicate a task.
    cur.execute("UPDATE tomorrow_notes SET is_promoted = 1 WHERE id = ? AND is_promoted = 0", (nid,))
    claimed = cur.rowcount
    note = cur.execute("SELECT * FROM tomorrow_notes WHERE id = ?", (nid,)).fetchone()
    if not note:
        return None
    if not claimed:
        return note["todo_id"]
    cur.execute(
        "INSERT INTO urgent_todos (title, priority, is_done, due_date, note, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (note["content"], note["priority"] or "high", note["is_done"], note["target_date"],
         note["note"], note["created_at"], now_iso()),
    )
    todo_id = cur.lastrowid
    cur.execute("UPDATE tomorrow_notes SET todo_id = ? WHERE id = ?", (todo_id, nid))
    return todo_id


@app.get("/api/tomorrow-notes", tags=["7.待办速记"], dependencies=[Depends(verify_auth)])
def list_tomorrow_notes():
    with db_cursor() as cur:
        return cur.execute(
            "SELECT n.id, n.todo_id, n.is_promoted, n.created_at, "
            "COALESCE(t.title,n.content) AS content, COALESCE(t.priority,n.priority) AS priority, "
            "COALESCE(t.note,n.note) AS note, COALESCE(t.is_done,n.is_done) AS is_done, "
            "COALESCE(t.due_date,n.target_date) AS target_date FROM tomorrow_notes n "
            "LEFT JOIN urgent_todos t ON t.id=n.todo_id ORDER BY is_done, target_date, n.id DESC"
        ).fetchall()


@app.post("/api/tomorrow-notes", tags=["7.待办速记"], dependencies=[Depends(verify_auth)])
def create_tomorrow_note(body: TomorrowNoteCreate):
    ts = now_iso()
    target = body.target_date or today_str()
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO tomorrow_notes (content, target_date, priority, note, is_promoted, is_done, created_at) VALUES (?, ?, ?, ?, 0, 0, ?)",
            (body.content.strip(), target, body.priority, body.note.strip(), ts),
        )
        nid = cur.lastrowid
        _link_note(cur, nid)
        row = cur.execute("SELECT * FROM tomorrow_notes WHERE id = ?", (nid,)).fetchone()
    return dict(row)


@app.patch("/api/tomorrow-notes/{nid}", tags=["7.待办速记"], dependencies=[Depends(verify_auth)])
def update_tomorrow_note(nid: int, body: TomorrowNoteUpdate):
    fields = {}
    if body.content is not None:
        fields["content"] = body.content.strip()
    if body.target_date is not None:
        fields["target_date"] = body.target_date
    if body.priority is not None:
        fields["priority"] = body.priority
    if body.note is not None:
        fields["note"] = body.note.strip()
    if body.is_done is not None:
        fields["is_done"] = 1 if body.is_done else 0
    if not fields:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db_cursor() as cur:
        cur.execute(f"UPDATE tomorrow_notes SET {sets} WHERE id = ?", (*fields.values(), nid))
        aliases = {"content": "title", "target_date": "due_date"}
        todo_sets = ", ".join(f"{aliases.get(k, k)} = ?" for k in fields)
        cur.execute(f"UPDATE urgent_todos SET {todo_sets}, updated_at = ? "
                    "WHERE id = (SELECT todo_id FROM tomorrow_notes WHERE id = ?)",
                    (*fields.values(), now_iso(), nid))
        row = cur.execute("SELECT * FROM tomorrow_notes WHERE id = ?", (nid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="速记不存在")
    return dict(row)


@app.post("/api/tomorrow-notes/{nid}/promote", tags=["7.待办速记"], dependencies=[Depends(verify_auth)])
def promote_note_to_todo(nid: int):
    """兼容旧版转入操作，已经合并的记录不再重复创建。"""
    with db_cursor() as cur:
        todo_id = _link_note(cur, nid)
        todo = cur.execute("SELECT * FROM urgent_todos WHERE id = ?", (todo_id,)).fetchone()
    if not todo:
        raise HTTPException(status_code=404, detail="该速记已转入或不存在")
    return {"ok": True, "todo": todo}


@app.delete("/api/tomorrow-notes/{nid}", tags=["7.待办速记"], dependencies=[Depends(verify_auth)])
def delete_tomorrow_note(nid: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM urgent_todos WHERE id = (SELECT todo_id FROM tomorrow_notes WHERE id = ?)", (nid,))
        cur.execute("DELETE FROM tomorrow_notes WHERE id = ?", (nid,))
    return {"ok": True}


# ==================== Settings ====================


@app.get("/api/settings", tags=["系统"], dependencies=[Depends(verify_auth)])
def get_settings():
    with db_cursor() as cur:
        settings = {r["key"]: r["value"] for r in cur.execute("SELECT key, value FROM app_settings").fetchall()}
    return {
        "feishu_bot_webhook": settings.get("feishu_bot_webhook", ""),
        "last_approval_sync": settings.get("last_approval_sync", ""),
        "last_payment_sync": settings.get("last_payment_sync", ""),
        "api_key_hint": WORKBENCH_API_KEY[:6] + "******",
    }


@app.post("/api/settings", tags=["系统"], dependencies=[Depends(verify_auth)])
def update_settings(body: SettingsUpdate):
    if body.feishu_bot_webhook is not None:
        with db_cursor() as cur:
            cur.execute(
                "INSERT INTO app_settings (key, value) VALUES ('feishu_bot_webhook', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (body.feishu_bot_webhook.strip(),),
            )
    return {"ok": True}


@app.post("/api/admin/clear-all", tags=["系统"], dependencies=[Depends(verify_auth)])
def admin_clear_all():
    clear_all_data()
    return {"ok": True}


class DiscardFollowUpBody(BaseModel):
    title_prefix: Optional[str] = Field(
        None,
        description="仅处理该客户（按客户姓名或公寓名匹配）的待跟进提醒；不传则处理全部",
    )


@app.post("/api/admin/follow-ups/discard", tags=["系统"], dependencies=[Depends(verify_auth)])
def admin_discard_follow_ups(body: Optional[DiscardFollowUpBody] = None):
    """把历史客户待跟进提醒标记为已处理，挡住「相对日期被按今天重新解析」后再次触发的提醒。

    两步：
    1. 未生成的待跟进提醒（follow_up_tasks.is_synced=0）标记为已处理；
    2. 仍处于未完成状态的「【客户跟进】」待办标记为已完成（保留记录，不物理删除）。
    """
    name = (body.title_prefix if body else None) or ""
    ts = now_iso()
    with db_cursor() as cur:
        if name:
            rows = cur.execute(
                "SELECT * FROM follow_up_tasks WHERE is_synced = 0 AND "
                "(customer_name = ? OR apartment_name = ?)",
                (name, name),
            ).fetchall()
            open_todos = cur.execute(
                "SELECT id, title, due_date FROM urgent_todos WHERE is_done = 0 AND "
                "(title LIKE ? OR title LIKE ?)",
                (f"%：{name}：%", f"%{name}%"),
            ).fetchall()
        else:
            rows = cur.execute("SELECT * FROM follow_up_tasks WHERE is_synced = 0").fetchall()
            open_todos = cur.execute(
                "SELECT id, title, due_date FROM urgent_todos WHERE is_done = 0"
            ).fetchall()
            open_todos = [t for t in open_todos if (t["title"] or "").startswith("【客户跟进】")]
        discarded = []
        for item in rows:
            cur.execute("UPDATE follow_up_tasks SET is_synced = 1, synced_at = ? WHERE id = ?", (ts, item["id"]))
            discarded.append(
                {
                    "id": item["id"],
                    "customer_name": item["customer_name"],
                    "apartment_name": item["apartment_name"],
                    "content": item["content"],
                    "target_date": item["target_date"],
                }
            )
        touched = []
        for todo in open_todos:
            if name and not (todo["title"] or "").startswith("【客户跟进】"):
                continue
            cur.execute("UPDATE urgent_todos SET is_done = 1, updated_at = ? WHERE id = ?", (ts, todo["id"]))
            touched.append(todo["id"])
    return {"ok": True, "discarded": discarded, "todos_marked_done": touched}


# ==================== Static PWA ====================

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


NO_CACHE_HEADERS = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}


# Changing the HTML also changes the worker script, triggering a new shell install.
SHELL_TEMPLATE = (STATIC_DIR / "index.html").read_text(encoding="utf-8").replace("__APP_VERSION__", APP_VERSION)
SHELL_ID = hashlib.sha256(SHELL_TEMPLATE.encode()).hexdigest()[:20]
SHELL_HTML = SHELL_TEMPLATE.replace("__SHELL_ID__", SHELL_ID)


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    script = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    return Response(f'const SHELL_ID = "{SHELL_ID}";\n' + script,
                    media_type="application/javascript", headers=NO_CACHE_HEADERS)


@app.get("/manifest.json", include_in_schema=False)
def manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json", headers=NO_CACHE_HEADERS)


@app.get("/", include_in_schema=False)
def index():
    # LAN HTTP clients cannot register a worker. Permit browser reuse of the public shell only.
    return Response(SHELL_HTML, media_type="text/html", headers={
        "Cache-Control": "private, no-cache, stale-if-error=604800",
        "X-Workbench-Shell": SHELL_ID,
    })
