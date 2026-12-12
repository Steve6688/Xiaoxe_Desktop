"""数据报表聚合：未成交客户台账 / 已成交客户回款台账。

口径约定（与业务确认）：
- 预计成交时间、预计回款时间支持 `YYYY-MM` 或 `YYYY-MM-DD`。
- 逾期：预计时间早于本月（不含本月）且仍未成交/未回款，单列「逾期」，
  同时计入本月预计金额，避免漏看。
- 未来每月：以本月为起点向后推 12 个月（含本月）。
"""

from datetime import date
from typing import Dict, List, Optional

from .db import db_cursor


def _parse_amount(value) -> float:
    """金额字段兼容 "120000"、"120,000"、"12万"、"￥120000" 等写法。"""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("，", "").replace("￥", "").replace("¥", "")
    if not text:
        return 0.0
    multiplier = 1.0
    if text.endswith("万"):
        multiplier = 10000.0
        text = text[:-1]
    try:
        return float(text) * multiplier
    except ValueError:
        return 0.0


def _month_key(value: Optional[str]) -> Optional[str]:
    """把 `YYYY-MM` / `YYYY-MM-DD` 归一成 `YYYY-MM`，无法解析返回 None。"""
    if not value:
        return None
    text = str(value).strip().replace("/", "-")
    parts = text.split("-")
    if len(parts) < 2:
        return None
    year, month = parts[0], parts[1]
    if not (year.isdigit() and len(year) == 4):
        return None
    try:
        month_int = int(month)
    except ValueError:
        return None
    if not 1 <= month_int <= 12:
        return None
    return f"{year}-{month_int:02d}"


def _month_range(start: str, count: int) -> List[str]:
    year, month = int(start[:4]), int(start[5:7])
    result = []
    for _ in range(count):
        result.append(f"{year}-{month:02d}")
        month += 1
        if month > 12:
            month = 1
            year += 1
    return result


def _filter_items(items: List[Dict], view: str, year: Optional[str], month: Optional[str]) -> List[Dict]:
    """按年/月筛选台账明细，直接匹配数据自身的月份（不做未来 12 个月限制）。"""
    if view == "year" and year:
        return [x for x in items if x["month"] and x["month"].startswith(f"{year}-")]
    if view == "month" and year and month:
        target = f"{year}-{int(month):02d}"
        return [x for x in items if x["month"] == target]
    return items


def _summarize(rows: List[Dict], today: str) -> Dict:
    current_month = today[:7]
    overdue = [r for r in rows if r["month"] and r["month"] < current_month]
    overdue_amount = sum(r["amount"] for r in overdue)

    bucket: Dict[str, Dict[str, float]] = {}
    for r in rows:
        key = r["month"] or "unplanned"
        item = bucket.setdefault(key, {"amount": 0.0, "count": 0, "units": 0})
        item["amount"] += r["amount"]
        item["count"] += 1
        item["units"] += r.get("units", 0)

    # 逾期金额计入本月
    if current_month not in bucket:
        bucket[current_month] = {"amount": 0.0, "count": 0, "units": 0}
    bucket[current_month]["amount"] += overdue_amount
    bucket[current_month]["count"] += len(overdue)

    return {"bucket": bucket, "overdue_amount": overdue_amount, "overdue_count": len(overdue)}


def _trend(bucket: Dict[str, Dict[str, float]], start_month: str, months: int = 12) -> List[Dict]:
    return [
        {
            "month": m,
            "amount": round(bucket.get(m, {}).get("amount", 0.0), 2),
            "count": bucket.get(m, {}).get("count", 0),
            "units": bucket.get(m, {}).get("units", 0),
        }
        for m in _month_range(start_month, months)
    ]


def deal_report(view: str = "all", year: Optional[str] = None, month: Optional[str] = None, *, rows: Optional[List[Dict]] = None) -> Dict:
    """未成交客户数据报表台账。"""
    today = date.today().isoformat()
    current_month = today[:7]
    if rows is None:
        with db_cursor() as cur:
            rows = [
                dict(r)
                for r in cur.execute(
                    "SELECT id, category, name, phone, apartment_name, unit_count, expected_amount, expected_deal_date, created_at "
                    "FROM customers WHERE is_closed = 0 ORDER BY expected_deal_date, id DESC"
                ).fetchall()
            ]

    items = []
    excluded_count = 0
    for r in rows:
        units = int(r.get("unit_count") or 0)
        amount = _parse_amount(r.get("expected_amount"))
        # 套数与金额都没填的客户不纳入统计，避免台账被空行污染
        if units <= 0 and amount <= 0:
            excluded_count += 1
            continue
        items.append(
            {
                "id": r["id"],
                "category": r["category"],
                "name": r["name"],
                "phone": r.get("phone") or "",
                "apartment_name": r.get("apartment_name") or "",
                "units": units,
                "amount": amount,
                "expected_date": r.get("expected_deal_date") or "",
                "month": _month_key(r.get("expected_deal_date")),
            }
        )

    summary = _summarize(items, today)
    bucket = summary["bucket"]
    trend = _trend(bucket, current_month)

    filtered = _filter_items(items, view, year, month)
    total_amount = round(sum(x["amount"] for x in filtered), 2)
    total_units = sum(x["units"] for x in filtered)

    return {
        "type": "deal",
        "today": today,
        "current_month": current_month,
        "view": view,
        "months": trend and [t["month"] for t in trend],
        "items": filtered,
        "total_amount": total_amount,
        "total_units": total_units,
        "total_count": len(filtered),
        "excluded_count": excluded_count,
        "overdue_amount": round(summary["overdue_amount"], 2),
        "overdue_count": summary["overdue_count"],
        "current_month_amount": round(bucket.get(current_month, {}).get("amount", 0.0), 2),
        "next_month_amount": round(bucket.get(_month_range(current_month, 2)[1], {}).get("amount", 0.0), 2),
        "trend": trend,
    }


def payment_report(view: str = "all", year: Optional[str] = None, month: Optional[str] = None, *, rows: Optional[List[Dict]] = None) -> Dict:
    """已成交客户回款数据报表台账（未回款部分）。"""
    today = date.today().isoformat()
    current_month = today[:7]
    if rows is None:
        with db_cursor() as cur:
            rows = [
                dict(r)
                for r in cur.execute(
                    "SELECT id, customer_name, task_title, amount, due_date, expected_pay_date, status, assignee, note "
                    "FROM payment_tasks WHERE status != 'paid' ORDER BY expected_pay_date, id DESC"
                ).fetchall()
            ]

    items = []
    for r in rows:
        date_value = r.get("expected_pay_date") or r.get("due_date") or ""
        month_key = _month_key(date_value)
        items.append(
            {
                "id": r["id"],
                "customer_name": r["customer_name"],
                "task_title": r["task_title"],
                "amount": _parse_amount(r.get("amount")),
                "expected_date": date_value,
                "due_date": r.get("due_date") or "",
                "assignee": r.get("assignee") or "",
                "note": r.get("note") or "",
                "month": month_key,
            }
        )

    summary = _summarize(items, today)
    bucket = summary["bucket"]
    trend = _trend(bucket, current_month)

    filtered = _filter_items(items, view, year, month)
    total_amount = round(sum(x["amount"] for x in filtered), 2)

    # 按客户维度汇总
    customer_map: Dict[str, Dict] = {}
    for x in filtered:
        key = x["customer_name"]
        node = customer_map.setdefault(key, {"customer_name": key, "total_amount": 0.0, "count": 0, "items": []})
        node["total_amount"] += x["amount"]
        node["count"] += 1
        node["items"].append(x)
    customers = sorted(customer_map.values(), key=lambda c: -c["total_amount"])
    for c in customers:
        c["total_amount"] = round(c["total_amount"], 2)

    return {
        "type": "payment",
        "today": today,
        "current_month": current_month,
        "view": view,
        "months": trend and [t["month"] for t in trend],
        "items": filtered,
        "customers": customers,
        "total_amount": total_amount,
        "total_count": len(filtered),
        "overdue_amount": round(summary["overdue_amount"], 2),
        "overdue_count": summary["overdue_count"],
        "current_month_amount": round(bucket.get(current_month, {}).get("amount", 0.0), 2),
        "next_month_amount": round(bucket.get(_month_range(current_month, 2)[1], {}).get("amount", 0.0), 2),
        "trend": trend,
    }