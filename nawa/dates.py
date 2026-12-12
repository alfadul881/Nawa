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


EN_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
AR_DAY_WORDS = ["الاثنين|الإثنين|الاتنين", "الثلاثاء|الثلاثا", "الأربعاء|الاربعاء|الاربعا", "الخميس", "الجمعة|الجمعه",
                "السبت", "الأحد|الاحد"]


def resolve_relative(text: str, now: datetime) -> list[str]:
    """Deterministic resolution of weekday references, so the planner gives the same answer every time.
    Convention (stated to the customer): "next/this/coming <weekday>" = the first such weekday after today;
    "<weekday> after next" = one week later."""
    import re

    t = text.lower()
    out = []
    for i, name in enumerate(EN_DAYS):
        if re.search(rf"\b{name}\b", t) or re.search(rf"\b{name[:3]}\b", t) or re.search(AR_DAY_WORDS[i], text):
            first = next_weekday(now, i).date()
            later = (first + timedelta(days=7))
            if re.search(rf"{name} after next|after next {name}", t) or re.search(rf"({AR_DAY_WORDS[i]}).{{0,6}}(اللي بعده|الي بعده)", text):
                out.append(f"'{name.title()} after next' = {later:%a %Y-%m-%d}")
            else:
                out.append(f"'{name.title()}' / 'next {name.title()}' = {first:%a %Y-%m-%d} (first {name.title()} after today; "
                           f"the following one is {later:%Y-%m-%d})")
    if re.search(r"\btomorrow\b|بكرة|بكره|غدا|غداً", text.lower()):
        out.append(f"'tomorrow' = {(now + timedelta(days=1)):%a %Y-%m-%d}")
    if re.search(r"\btonight\b|\btoday\b|الليلة|الليله|اليوم", text.lower()):
        out.append(f"'today/tonight' = {now:%a %Y-%m-%d}")
    if re.search(r"\bthis weekend\b|\bweekend\b|الويكند|نهاية الأسبوع|نهاية الاسبوع", text.lower()):
        fri = next_weekday(now, 4) if now.weekday() != 4 else now
        out.append(f"'weekend' = Fri {fri:%Y-%m-%d} to Sat {(fri + timedelta(days=1)):%Y-%m-%d} (Saudi weekend)")
    return out
