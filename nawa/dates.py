"""Deterministic date context. The planner model resolves relative dates against this calendar
instead of doing calendar arithmetic itself (cheap and reliable)."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def now_local(tz: str = "Asia/Riyadh") -> datetime:
    return datetime.now(ZoneInfo(tz))


def calendar_context(now: datetime, days: int = 21) -> str:
    lines = [f"Now: {now:%A %Y-%m-%d %H:%M} ({now.tzinfo}). Saudi weekend = Friday+Saturday."]
    for i in range(days):
        d = now.date() + timedelta(days=i)
        tag = "today" if i == 0 else ("tomorrow" if i == 1 else "")
        lines.append(f"{d:%a %Y-%m-%d} / {AR_DAYS[d.weekday()]} {tag}".rstrip())
    return "\n".join(lines)


def next_weekday(now: datetime, weekday: int) -> datetime:
    """'next Thursday' convention used by Nawa: the first occurrence strictly after today.
    The planner states this assumption to the customer when it matters."""
    delta = (weekday - now.weekday()) % 7 or 7
    return now + timedelta(days=delta)
