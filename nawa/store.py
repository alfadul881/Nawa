"""SQLite persistence: cost ledger, personal memory, operational site knowledge, run log."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import PRICES_USD_PER_MTOK, USD_TO_SAR, settings

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY, ts REAL, run_id TEXT, purpose TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER,
  cost_usd REAL, cost_sar REAL, kind TEXT DEFAULT 'estimated'
);
CREATE TABLE IF NOT EXISTS memory (
  key TEXT PRIMARY KEY, value TEXT, status TEXT, source TEXT, updated REAL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS knowledge (
  domain TEXT, category TEXT, lesson TEXT, successes INTEGER DEFAULT 0, failures INTEGER DEFAULT 0,
  created REAL, last_validated REAL, PRIMARY KEY (domain, lesson)
);
CREATE TABLE IF NOT EXISTS sites (
  domain TEXT PRIMARY KEY, category TEXT, entry_url TEXT, notes TEXT,
  successes INTEGER DEFAULT 0, failures INTEGER DEFAULT 0, last_status TEXT, updated REAL
);
CREATE TABLE IF NOT EXISTS search_cache (query TEXT PRIMARY KEY, results TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS showtimes_cache (key TEXT PRIMARY KEY, findings TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, ts REAL, request TEXT, status TEXT, duration_s REAL, cost_sar REAL, summary TEXT
);
"""


def _ledger_append(row: dict) -> None:
    path = settings.spend_ledger
    new = not path.exists()
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write(json.dumps({"ts": round(time.time(), 3), "run_id": "opening", "purpose": "opening_balance",
                                "model": "", "sar": round(_OPENING[0], 6)}) + "\n")
        f.write(json.dumps(row) + "\n")


_OPENING = [0.0]  # spend already in the database when the ledger file is first created


def _ledger_total() -> float:
    path = settings.spend_ledger
    if not path.exists():
        return 0.0
    tot = 0.0
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                tot += float(json.loads(line).get("sar", 0))
            except (ValueError, AttributeError):
                pass
    return tot


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or settings.data_dir / "nawa.db"
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        self.db.commit()
        if not settings.spend_ledger.exists():
            _OPENING[0] = float(self._all("SELECT COALESCE(SUM(cost_sar),0) s FROM ledger")[0]["s"])
            _ledger_append({"ts": round(time.time(), 3), "run_id": "opening", "purpose": "ledger_created", "model": "", "sar": 0})
        self._purge_transient_lessons()
        self._load_seed_knowledge()

    def _load_seed_knowledge(self) -> None:
        seed = Path(__file__).parent / "knowledge_seed.json"
        try:
            data = json.loads(seed.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for item in data.get("lessons", []):
            self.add_lesson(item["domain"], item.get("category", ""), item["lesson"], True)
        for dom, route in data.get("routes", {}).items():
            if not dom.startswith("_") and not self.route_get(dom):
                self.route_set(dom, route)

    def _purge_transient_lessons(self) -> None:
        """Startup hygiene: drop transient-state lessons, lessons for never-loaded domains, and near-duplicates."""
        loaded = {r["domain"] for r in self._all("SELECT domain FROM sites WHERE successes > 0")}
        kept: dict[str, list[set]] = {}
        for r in self._all("SELECT domain, lesson FROM knowledge ORDER BY successes DESC, last_validated DESC"):
            toks = self._tokens(r["lesson"])
            dup = any(len(toks & o) / max(1, min(len(toks), len(o))) >= 0.6 for o in kept.get(r["domain"], []))
            if self.TRANSIENT.search(r["lesson"]) or (loaded and r["domain"] not in loaded) or dup:
                self._exec("DELETE FROM knowledge WHERE domain=? AND lesson=?", (r["domain"], r["lesson"]))
            else:
                kept.setdefault(r["domain"], []).append(toks)

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # ---------- cost ledger ----------
    @staticmethod
    def estimate_usd(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float:
        pi, po = PRICES_USD_PER_MTOK.get(model, (5.0, 25.0))
        return (inp * pi + cache_read * pi * 0.1 + cache_write * pi * 1.25 + out * po) / 1_000_000

    def record_usage(self, run_id: str, purpose: str, model: str, inp: int, out: int,
                     cache_read: int = 0, cache_write: int = 0, extra_usd: float = 0.0) -> float:
        usd = self.estimate_usd(model, inp, out, cache_read, cache_write) + extra_usd
        sar = usd * USD_TO_SAR
        _ledger_append({"ts": round(time.time(), 3), "run_id": run_id, "purpose": purpose, "model": model, "in": inp,
                        "out": out, "cache_read": cache_read, "cache_write": cache_write, "sar": round(sar, 6)})
        self._exec(
            "INSERT INTO ledger (ts, run_id, purpose, model, input_tokens, output_tokens, cache_read, cache_write, cost_usd, cost_sar) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (time.time(), run_id, purpose, model, inp, out, cache_read, cache_write, usd, sar),
        )
        return sar

    def total_spend_sar(self, run_id: str | None = None) -> float:
        if not run_id:
            # The durable ledger file is the financial record; it survives database resets.
            return max(_ledger_total(), float(self._all("SELECT COALESCE(SUM(cost_sar),0) s FROM ledger")[0]["s"]))
        if run_id:
            rows = self._all("SELECT COALESCE(SUM(cost_sar),0) s FROM ledger WHERE run_id=?", (run_id,))
        else:
            rows = self._all("SELECT COALESCE(SUM(cost_sar),0) s FROM ledger")
        return float(rows[0]["s"])

    def ledger_summary(self) -> dict:
        by_model = self._all(
            "SELECT model, purpose, COUNT(*) calls, SUM(input_tokens) input_tokens, SUM(output_tokens) output_tokens, "
            "SUM(cache_read) cache_read, ROUND(SUM(cost_sar),4) cost_sar FROM ledger GROUP BY model, purpose"
        )
        return {"total_sar_estimated": round(self.total_spend_sar(), 4), "ledger_file": str(settings.spend_ledger), "budget_sar": settings.budget_sar,
                "breakdown": by_model, "note": "Estimated from token counts x list prices; not provider-confirmed."}

    # ---------- personal memory ----------
    def memory_enabled(self) -> bool:
        rows = self._all("SELECT value FROM settings WHERE key='memory_enabled'")
        return rows[0]["value"] == "1" if rows else True

    def set_memory_enabled(self, on: bool) -> None:
        self._exec("INSERT OR REPLACE INTO settings VALUES ('memory_enabled', ?)", ("1" if on else "0",))

    def route_get(self, domain: str) -> str:
        """The execution route that last worked for a site whose default browser route failed ('' = default)."""
        rows = self._all("SELECT value FROM settings WHERE key=?", ("route:" + domain,))
        return rows[0]["value"] if rows else ""

    def route_set(self, domain: str, route: str) -> None:
        self._exec("INSERT OR REPLACE INTO settings VALUES (?, ?)", ("route:" + domain, route))

    def memory_all(self) -> list[dict]:
        return self._all("SELECT * FROM memory ORDER BY key")

    def memory_set(self, key: str, value: str, status: str = "inferred", source: str = "conversation") -> None:
        existing = self._all("SELECT status FROM memory WHERE key=?", (key,))
        # Never downgrade a confirmed fact to inferred automatically.
        if existing and existing[0]["status"] == "confirmed" and status == "inferred":
            return
        self._exec("INSERT OR REPLACE INTO memory VALUES (?,?,?,?,?)", (key, value, status, source, time.time()))

    def memory_delete(self, key: str) -> None:
        self._exec("DELETE FROM memory WHERE key=?", (key,))

    # ---------- operational knowledge (non-personal) ----------
    def site_upsert(self, domain: str, category: str, entry_url: str, status: str) -> None:
        ok = 1 if status in ("success", "partial", "unavailable") else 0
        bad = 0 if ok else 1
        self._exec(
            "INSERT INTO sites (domain, category, entry_url, notes, successes, failures, last_status, updated) "
            "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(domain) DO UPDATE SET "
            "category=COALESCE(NULLIF(excluded.category,''), category), entry_url=COALESCE(NULLIF(excluded.entry_url,''), entry_url), "
            "successes=successes+excluded.successes, failures=failures+excluded.failures, "
            "last_status=excluded.last_status, updated=excluded.updated",
            (domain, category, entry_url, "", ok, bad, status, time.time()),
        )

    def add_productive_url(self, domain: str, url: str) -> None:
        """Remember deep links where verified facts were found (navigation knowledge, re-validated on every use)."""
        rows = self._all("SELECT notes FROM sites WHERE domain=?", (domain,))
        if not rows:
            return
        try:
            urls = json.loads(rows[0]["notes"] or "[]")
        except Exception:
            urls = []
        if url in urls:
            urls.remove(url)
        urls.insert(0, url)
        self._exec("UPDATE sites SET notes=? WHERE domain=?", (json.dumps(urls[:4]), domain))

    def productive_urls(self, domain: str) -> list[str]:
        rows = self._all("SELECT notes FROM sites WHERE domain=?", (domain,))
        try:
            return json.loads(rows[0]["notes"] or "[]") if rows else []
        except Exception:
            return []

    def sites(self, category: str | None = None) -> list[dict]:
        if category:
            return self._all("SELECT * FROM sites WHERE category=? ORDER BY successes DESC", (category,))
        return self._all("SELECT * FROM sites ORDER BY category, successes DESC")

    def lessons_for(self, domain: str, limit: int = 6) -> list[dict]:
        return self._all(
            "SELECT * FROM knowledge WHERE domain=? AND successes >= failures ORDER BY successes DESC, last_validated DESC LIMIT ?",
            (domain, limit),
        )

    # Lessons are procedural knowledge only. Transient states (blocked, unreachable, no results) must not become
    # "knowledge": in run 5 such a lesson made a worker discard showtimes it had read on the official page.
    TRANSIENT = re.compile(
        r"\b(unreachable|blocked|block|captcha|denied|error|not verified|unverified|cannot be reached|don'?t retry|"
        r"do not retry|failed|no results|not available|unavailable|snippet|fall ?back|no sessions|no showtimes|"
        r"empty (list|panel)|means no|reachability|protocol)\b|http2|err_\w+|net::", re.I)
    MAX_LESSONS_PER_DOMAIN = 8

    @staticmethod
    def _tokens(t: str) -> set:
        return set(re.findall(r"[a-z0-9\u0600-\u06ff/?=]+", t.lower())) - {"the", "a", "to", "and", "of", "on", "in", "is", "for", "then"}

    def add_lesson(self, domain: str, category: str, lesson: str, success: bool) -> None:
        if not domain or "." not in domain or not lesson.strip() or self.TRANSIENT.search(lesson):
            return
        # De-duplicate: a near-identical lesson reinforces the existing one instead of adding another.
        new = self._tokens(lesson)
        existing = self._all("SELECT lesson FROM knowledge WHERE domain=? ORDER BY successes - failures ASC, last_validated ASC", (domain,))
        dup = False
        for row in existing:
            old = self._tokens(row["lesson"])
            if new and old and len(new & old) / min(len(new), len(old)) >= 0.6:
                lesson, dup = row["lesson"], True
                break
        if not dup and len(existing) >= self.MAX_LESSONS_PER_DOMAIN:  # bounded: evict the weakest lesson
            self._exec("DELETE FROM knowledge WHERE domain=? AND lesson=?", (domain, existing[0]["lesson"]))
        now = time.time()
        self._exec(
            "INSERT INTO knowledge (domain, category, lesson, successes, failures, created, last_validated) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(domain, lesson) DO UPDATE SET successes=successes+excluded.successes, "
            "failures=failures+excluded.failures, last_validated=excluded.last_validated",
            (domain, category, lesson.strip()[:400], 1 if success else 0, 0 if success else 1, now, now),
        )

    def mark_lessons(self, domain: str, success: bool) -> None:
        """Validate (or invalidate) every lesson that was supplied to a worker for this domain."""
        col = "successes" if success else "failures"
        self._exec(f"UPDATE knowledge SET {col}={col}+1, last_validated=? WHERE domain=?", (time.time(), domain))

    def knowledge_all(self) -> list[dict]:
        return self._all("SELECT * FROM knowledge ORDER BY domain, successes DESC")

    # ---------- search cache (provider discovery is stable for days; live data is never cached) ----------
    def search_get(self, query: str, max_age_s: float = 7 * 86400) -> list[dict] | None:
        rows = self._all("SELECT results, ts FROM search_cache WHERE query=?", (query.strip().lower(),))
        if rows and time.time() - rows[0]["ts"] < max_age_s:
            return json.loads(rows[0]["results"])
        return None

    def search_put(self, query: str, results: list[dict]) -> None:
        if results:
            self._exec("INSERT OR REPLACE INTO search_cache VALUES (?,?,?)",
                       (query.strip().lower(), json.dumps(results, ensure_ascii=False), time.time()))

    # ---------- showtimes cache (schedules change slowly; seat availability is NEVER cached) ----------
    def showtimes_get(self, key: str, max_age_s: float = 1800) -> tuple[list[dict], float] | None:
        rows = self._all("SELECT findings, ts FROM showtimes_cache WHERE key=?", (key,))
        if rows and time.time() - rows[0]["ts"] < max_age_s:
            return json.loads(rows[0]["findings"]), rows[0]["ts"]
        return None

    def showtimes_put(self, key: str, findings: list[dict]) -> None:
        if findings:
            self._exec("INSERT OR REPLACE INTO showtimes_cache VALUES (?,?,?)",
                       (key, json.dumps(findings, ensure_ascii=False), time.time()))

    # ---------- runs ----------
    def run_save(self, run_id: str, request: str, status: str, duration_s: float, cost_sar: float, summary: Any) -> None:
        self._exec("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?)",
                   (run_id, time.time(), request, status, duration_s, cost_sar, json.dumps(summary, ensure_ascii=False)[:20000]))

    def runs(self, limit: int = 50) -> list[dict]:
        return self._all("SELECT * FROM runs ORDER BY ts DESC LIMIT ?", (limit,))


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store
