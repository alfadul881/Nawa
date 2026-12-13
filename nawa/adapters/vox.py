"""VOX Cinemas KSA: deterministic showtime reading from the public, server-rendered movie page.

Verified 2026-12-13 (acceptance/public-data-vox.md): ksa.voxcinemas.com serves its movie pages to plain, honestly
identified HTTP requests (robots.txt allows them), while its bot protection refuses automated browsers. So Nawa reads
showtimes this way (no browser) and offers seats/checkout in guided mode. Structure:
  <h3 class="highlight">Cinema - City</h3> ... <strong>Format</strong> ... <a class="action showtime" href=".../booking/<id>">7:30pm</a>
"""
from __future__ import annotations

import html as _html
import re
from datetime import date

from ..browser import fetch_readable

BASE = "https://ksa.voxcinemas.com"
TOKEN = re.compile(r'<h3[^>]*class="[^"]*highlight[^"]*"[^>]*>(.*?)</h3>|<strong[^>]*>(.*?)</strong>|'
                   r'<a[^>]*class="[^"]*showtime[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)


def _clean(s: str) -> str:
    return _html.unescape(re.sub(r"<[^>]+>|\s+", " ", s or "")).strip()


def parse_listing(page_html: str, city: str = "") -> list[dict]:
    """Sessions on a movie page, in page order: cinema, format, time (as printed), 24h time, booking url, session id."""
    out, cinema, fmt = [], "", ""
    for m in TOKEN.finditer(page_html):
        if m.group(1) is not None:
            cinema, fmt = _clean(m.group(1)), ""
        elif m.group(2) is not None:
            fmt = _clean(m.group(2))
        elif m.group(3) and cinema:
            t = _clean(m.group(4)).lower()
            mt = re.match(r"(\d{1,2}):(\d{2})\s*(am|pm)", t)
            h24 = ""
            if mt:
                h = int(mt.group(1)) % 12 + (12 if mt.group(3) == "pm" else 0)
                h24 = f"{h:02d}:{mt.group(2)}"
            url = m.group(3) if m.group(3).startswith("http") else BASE + m.group(3)
            out.append({"cinema": cinema, "format": fmt, "time": t, "time24": h24, "url": url,
                        "session_id": url.rstrip("/").rsplit("/", 1)[-1]})
    if city:
        c = city.lower()
        out = [s for s in out if c in s["cinema"].lower()]
    return out


def find_movie_url(home_html: str, title: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2]
    best, score = "", 0
    for href in set(re.findall(r'href="((?:https://ksa\.voxcinemas\.com)?/movies/[a-z0-9\-]+)"', home_html)):
        slug = href.rsplit("/", 1)[-1]
        sc = sum(w in slug for w in words)
        if sc > score:
            best, score = (href if href.startswith("http") else BASE + href), sc
    return best


async def showtimes(title: str, day: date, city: str, after: str = "") -> dict:
    """Read VOX showtimes for a film/day/city. Returns {"url", "sessions", "error"}."""
    home = await fetch_readable_raw(BASE + "/")
    if not home:
        return {"url": "", "sessions": [], "error": "VOX home page not readable by plain request"}
    movie = find_movie_url(home, title)
    if not movie:
        return {"url": "", "sessions": [], "error": f"no VOX movie page found for '{title}'"}
    url = f"{movie}?d={day:%Y%m%d}"
    page = await fetch_readable_raw(url)
    if not page:
        return {"url": url, "sessions": [], "error": "movie page not readable by plain request"}
    sess = parse_listing(page, city)
    if after:
        sess = [s for s in sess if s["time24"] and s["time24"] >= after]
    return {"url": url, "sessions": sess, "error": ""}


async def fetch_readable_raw(url: str) -> str:
    """Raw HTML via the same honest plain retrieval Nawa uses elsewhere."""
    import asyncio
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Nawa/1.0 personal assistant)",
                                               "Accept": "text/html"})

    def go():
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read(4_000_000).decode("utf-8", "replace") if r.status == 200 else ""
        except Exception:
            return ""
    return await asyncio.to_thread(go)
