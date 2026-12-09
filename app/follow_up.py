"""客户待跟进事项的日期解析：把「下周三，跟进采购」拆成到期日 + 事项内容。"""

import re
from datetime import date, timedelta
from typing import Optional, Tuple

_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}

_PATTERNS = [
    ("big_after_tomorrow", re.compile(r"^大后天")),
    ("after_tomorrow", re.compile(r"^后天")),
    ("tomorrow", re.compile(r"^明天")),
    ("today", re.compile(r"^今天")),
    ("next_week", re.compile(r"^下周([一二三四五六日天])")),
    ("this_week", re.compile(r"^本周([一二三四五六日天])")),
    ("weekday", re.compile(r"^星期([一二三四五六日天])")),
    ("week", re.compile(r"^周([一二三四五六日天])")),
    ("md", re.compile(r"^(\d{1,2})月(\d{1,2})日?")),
    ("iso", re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})")),
]

_SEPARATOR = re.compile(r"^[\s,，、:：;；\-—]+")


def _weekday_date(today: date, weekday: int, this_week: bool = False) -> date:
    monday = today - timedelta(days=today.weekday())
    target = monday + timedelta(days=weekday)
    if this_week:
        return target
    if target < today:
        target += timedelta(days=7)
    return target


def parse_follow_up(text: str, today: Optional[date] = None) -> Optional[Tuple[str, str]]:
    """解析一行待跟进事项。

    支持：今天 / 明天 / 后天 / 大后天 / 下周X / 本周X / 周X / 星期X /
    X月X日 / YYYY-MM-DD。返回 (目标日期 YYYY-MM-DD, 事项内容)，无日期返回 None。
    """
    today = today or date.today()
    line = (text or "").strip()
    if not line:
        return None

    target = None
    matched_len = 0
    for kind, pattern in _PATTERNS:
        match = pattern.match(line)
        if not match:
            continue
        matched_len = match.end()
        if kind == "today":
            target = today
        elif kind == "tomorrow":
            target = today + timedelta(days=1)
        elif kind == "after_tomorrow":
            target = today + timedelta(days=2)
        elif kind == "big_after_tomorrow":
            target = today + timedelta(days=3)
        elif kind in ("next_week", "this_week", "week", "weekday"):
            weekday = _WEEKDAYS.get(match.group(1), 0)
            if kind == "next_week":
                next_monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
                target = next_monday + timedelta(days=weekday)
            else:
                target = _weekday_date(today, weekday, this_week=(kind == "this_week"))
        elif kind == "md":
            month, day = int(match.group(1)), int(match.group(2))
            try:
                target = date(today.year, month, day)
            except ValueError:
                return None
            if target < today:
                try:
                    target = date(today.year + 1, month, day)
                except ValueError:
                    return None
        elif kind == "iso":
            try:
                target = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                return None
        break

    if target is None:
        return None

    rest = line[matched_len:]
    separator = _SEPARATOR.match(rest)
    if separator:
        rest = rest[separator.end():]
    return target.isoformat(), rest.strip() or line
