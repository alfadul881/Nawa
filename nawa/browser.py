"""Browser layer: one Chromium process, an isolated context per worker, semantic page snapshots,
robust actions with verification signals, sensitive-field protection, and web search via the browser."""
from __future__ import annotations

import asyncio
import base64
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote_plus, urlparse, parse_qs, unquote

from playwright.async_api import Browser, BrowserContext, Frame, Page, async_playwright

from .config import settings

SNAPSHOT_JS = (Path(__file__).parent / "snapshot.js").read_text(encoding="utf-8")
BUSY_JS = """() => !!document.querySelector('[aria-busy=true]') || Array.from(document.querySelectorAll(
  '[class*=spinner],[class*=loading],[class*=loader],[class*=skeleton],[class*=Spinner],[class*=Loading]')).some(e => {
  const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
  return r.width > 4 && r.height > 4 && s.display !== 'none' && s.visibility !== 'hidden' && parseFloat(s.opacity) > 0; })"""
FP_JS = ("() => location.href + '|' + document.body.innerText.length + '|' + document.querySelectorAll('*').length + '|' + "
         "document.querySelectorAll(':checked').length + '|' + document.querySelectorAll(':disabled,[aria-disabled=true],.Mui-disabled').length + '|' + "
         "document.querySelectorAll('[aria-selected=true],[aria-pressed=true],[aria-expanded=true]').length + '|' + Math.round(scrollY)")
MASK_CSS = ("input[type=password],input[autocomplete^=cc-],input[autocomplete=one-time-code],"
            "input[name*=card i],input[name*=cvv i],input[name*=cvc i],input[name*=otp i]"
            "{filter:blur(8px)!important;-webkit-text-security:disc!important}")


def domain_of(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


@dataclass
class Snapshot:
    url: str
    title: str
    elements: list[dict]
    text: str
    busy: bool
    flags: list[str]
    scroll: str
    tabs: list[str]
    frames: dict[int, Frame] = field(default_factory=dict, repr=False)

    def render(self, max_elements: int = 160, max_text: int = 6000) -> str:
        """Compact, model-facing description of the page."""
        inview = [e for e in self.elements if e["inView"]]
        offview = [e for e in self.elements if not e["inView"]]
        chosen = inview[:max_elements]
        if len(chosen) < max_elements:
            chosen += offview[: max_elements - len(chosen)]
        lines = []
        for e in chosen:
            kind = e["role"] or e["tag"]
            if e["type"] and e["tag"] == "input":
                kind += f":{e['type']}"
            s = f"[{e['id']}] {kind} \"{e['label']}\""
            if e["value"]:
                s += f" value=\"{e['value']}\""
            if e["sensitive"]:
                s += " (SENSITIVE: customer takeover only)"
            if e["states"]:
                s += " {" + ",".join(e["states"]) + "}"
            if e["href"] and not e["href"].startswith("javascript"):
                s += f" -> {e['href'][:80]}"
            if not e["inView"]:
                s += " (off-screen)"
            lines.append(s)
        hidden = len(self.elements) - len(chosen)
        txt = self.text[:max_text]
        more = f"\n…(page text truncated; {len(self.text) - max_text} more chars, use find_text)" if len(self.text) > max_text else ""
        return (
            f"URL: {self.url}\nTITLE: {self.title}\nTABS: {self.tabs}\nSCROLL: {self.scroll}\n"
            f"STATUS: {'LOADING' if self.busy else 'idle'}{' FLAGS: ' + ','.join(self.flags) if self.flags else ''}\n"
            f"INTERACTIVE ELEMENTS ({len(self.elements)} total{', ' + str(hidden) + ' not shown, use find_text' if hidden > 0 else ''}):\n"
            + "\n".join(lines)
            + f"\n\nVISIBLE TEXT:\n{txt}{more}"
        )

    def find(self, query: str, limit: int = 40) -> str:
        q = query.lower()
        hits = [e for e in self.elements if q in (e["label"] + " " + e["value"] + " " + e["href"]).lower()]
        out = [f"[{e['id']}] {e['role'] or e['tag']} \"{e['label']}\" {{{','.join(e['states'])}}}" for e in hits[:limit]]
        idx = [m.start() for m in re.finditer(re.escape(q), self.text.lower())][:8]
        snippets = [self.text[max(0, i - 160): i + 240] for i in idx]
        return (f"Elements matching '{query}' ({len(hits)}):\n" + "\n".join(out) +
                f"\n\nText matches ({len(idx)}):\n" + "\n---\n".join(snippets))


# Buttons that submit a payment. Nawa never presses these; the customer does, during the secure takeover.
PAY_RE = re.compile(r"^\s*(pay|pay now|pay sar.*|pay \d.*|confirm (and|&) pay|confirm payment|complete (payment|purchase|order)|"
                    r"place (order|booking)|buy now|purchase|submit payment|ادفع.*|إتمام الدفع|اتمام الدفع|تأكيد الدفع|إدفع.*)\s*$", re.I)


def failure_cause(msg: str = "", status=None, flags=()) -> str:
    """Why a page failed, so recovery picks a fitting alternative instead of repeating the same action.
    denied / human_check are real access controls: respected, never worked around."""
    m = (msg or "").upper()
    if "access_block" in flags or status in (401, 403, 429, 451):
        return "denied"
    if "challenge" in flags:
        return "human_check"
    if "ERR_NAME_NOT_RESOLVED" in m:
        return "dns"
    if any(k in m for k in ("ERR_HTTP2", "ERR_QUIC", "ERR_SSL", "ERR_CERT", "PROTOCOL", "NS_ERROR_NET_INTERRUPT")):
        return "protocol"
    if "TIMEOUT" in m:
        return "timeout"
    if any(k in m for k in ("ERR_CONNECTION", "ERR_EMPTY_RESPONSE", "ERR_NETWORK", "ERR_ADDRESS", "NS_ERROR_CONNECTION",
                            "NS_ERROR_NET_RESET", "NS_ERROR_NET", "NS_ERROR_PROXY", "KCFERRORDOMAIN", "WEBKIT")):
        return "network"
    if isinstance(status, int) and status >= 500:
        return "server"
    return "unknown" if msg else ""


# Alternative routes for a site that fails for technical reasons (protocol/network/timeout/server). Each is an ordinary,
# undisguised browser: another supported engine, or the site's own mobile web. Never used against "denied"/"human_check".
ALT_ROUTES = ("firefox", "mobile")


async def fetch_readable(url: str, timeout: float = 12.0) -> dict:
    """Direct public page retrieval over plain HTTP/1.1 (no browser): status, readable text, embedded JSON data
    (JSON-LD, __NEXT_DATA__ etc.) and links. Identifies itself honestly."""
    import html as _html
    import json as _json
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Nawa/1.0 personal assistant)",
                                               "Accept-Language": "ar-SA,ar;q=0.9,en;q=0.8"})

    def go():
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(3_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except Exception as e:  # network/protocol failure
            return None, f"ERROR {type(e).__name__}: {e}"
    status, body = await asyncio.to_thread(go)
    if status != 200 or not body:
        return {"status": status, "text": "", "data": [], "links": [], "error": body[:200] if status is None else ""}
    data = re.findall(r"<script[^>]+(?:application/ld\+json|__NEXT_DATA__|__NUXT__)[^>]*>(.*?)</script>", body, re.S | re.I)
    data = [d.strip()[:6000] for d in data if d.strip()][:4]
    links = [(_html.unescape(t).strip()[:60], h) for h, t in
             re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', body, re.S | re.I)][:200]
    links = [(re.sub(r"<[^>]+>", " ", t).strip(), h) for t, h in links if h.startswith(("http", "/"))]
    text = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", body, flags=re.S | re.I)
    text = _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))).strip()
    if re.search(r"attention required|you have been blocked|just a moment|access denied", text[:2000], re.I):
        return {"status": 403, "text": "", "data": [], "links": [], "error": "access refused"}
    return {"status": status, "text": text[:12000], "data": data, "links": [l for l in links if l[0]][:80], "error": ""}


class BrowserHub:
    """Owns the Playwright browser; hands out isolated sessions."""

    def __init__(self):
        self._pw = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def browser(self) -> Browser:
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                self._pw = self._pw or await async_playwright().start()
                kw = dict(headless=settings.headless, args=["--lang=en-US"])
                path = settings.chrome_path or (
                    os.path.exists("/usr/bin/google-chrome") and settings.browser_channel != "chrome" and "/usr/bin/google-chrome") or None
                if path:
                    kw["executable_path"] = path
                elif settings.browser_channel:
                    kw["channel"] = settings.browser_channel
                self._browser = await self._pw.chromium.launch(**kw)
            return self._browser

    # ---- customer profiles: one persistent, isolated browser profile per customer, encrypted at rest when idle ----
    @property
    def checkout_ctx(self):
        ctxs = getattr(self, "ctxs", {})
        return ctxs.get(getattr(self, "_last_customer", "default")) if ctxs else None

    async def profile(self, customer: str = "default") -> BrowserContext:
        """The customer's persistent browser profile: Saudi locale and timezone, real browser, cookies and site logins
        kept between tasks (never shown to a model). Strictly one profile per customer; sealed (encrypted) when idle.
        Nothing here hides automation; sites that refuse automation are respected."""
        from . import profiles
        customer = profiles.check_id(customer)
        async with self._lock:
            self.ctxs = getattr(self, "ctxs", {})
            self.last_used = getattr(self, "last_used", {})
            self.last_used[customer] = time.time()
            self._last_customer = customer
            ctx = self.ctxs.get(customer)
            if ctx is not None:
                return ctx
            self._pw = self._pw or await async_playwright().start()
            lat, lon = (float(x) for x in os.environ.get("NAWA_GEO", "21.5433,39.1728").split(","))
            kw = dict(headless=settings.headless, args=["--lang=ar-SA"], locale="ar-SA", timezone_id=settings.timezone,
                      viewport={"width": 1366, "height": 900}, geolocation={"latitude": lat, "longitude": lon},
                      permissions=["geolocation"], accept_downloads=True)
            # No forced Accept-Language header: locale already sets the browser's own, and a forced header also
            # overrides sites' API calls (Muvi rejected them: "accept-language must be a valid enum value").
            path = settings.chrome_path or (
                os.path.exists("/usr/bin/google-chrome") and settings.browser_channel != "chrome" and "/usr/bin/google-chrome") or None
            if path:
                kw["executable_path"] = path
            elif settings.browser_channel:
                kw["channel"] = settings.browser_channel
            d = profiles.open_dir(customer)  # decrypts a sealed profile
            ctx = await self._pw.chromium.launch_persistent_context(str(d.resolve()), **kw)
            self.ctxs[customer] = ctx
            self.warm = getattr(self, "warm", {})
            return ctx

    async def seal_idle(self, idle_s: float, busy: set[str]) -> list[str]:
        """Close and encrypt profiles not used for idle_s seconds (and not used by a running task)."""
        from . import profiles
        sealed = []
        for cust, ctx in list(getattr(self, "ctxs", {}).items()):
            if cust in busy or time.time() - self.last_used.get(cust, 0) < idle_s:
                continue
            async with self._lock:
                self.ctxs.pop(cust, None)
                try:
                    await ctx.close()
                except Exception:
                    pass
                profiles.seal(cust)
                sealed.append(cust)
        return sealed

    async def revoke(self, customer: str) -> None:
        """Customer-controlled revocation: closes the profile and deletes it (logins, cookies) everywhere."""
        from . import profiles
        customer = profiles.check_id(customer)
        ctx = getattr(self, "ctxs", {}).pop(customer, None)
        if ctx:
            try:
                await ctx.close()
            except Exception:
                pass
        profiles.delete(customer)

    async def session(self, customer: str = "default") -> "BrowserSession":
        ctx = await self.profile(customer)
        return BrowserSession(ctx, await ctx.new_page(), shared=True)

    async def alt_session(self, route: str) -> "BrowserSession | None":
        """An isolated session on an alternative route (see ALT_ROUTES), or None if that route is not installed."""
        self._pw = self._pw or await async_playwright().start()
        common = dict(locale="ar-SA", timezone_id=settings.timezone, accept_downloads=True)
        try:
            if route == "firefox":
                fx = getattr(self, "_firefox", None)
                if fx is None or not fx.is_connected():
                    fx = self._firefox = await self._pw.firefox.launch(headless=settings.headless)
                ctx = await fx.new_context(viewport={"width": 1366, "height": 900}, **common)
            elif route == "mobile":
                dev = dict(self._pw.devices["Pixel 7"])
                dev.pop("default_browser_type", None)
                ctx = await (await self.browser()).new_context(**dev, **common)
            else:
                return None
        except Exception:
            return None  # engine not installed / failed to start: try the next route
        return BrowserSession(ctx, await ctx.new_page(), shared=False)

    async def checkout_session(self, customer: str = "default") -> "BrowserSession":
        """Authorized purchases run in the customer's own persistent profile: sites they logged into during an earlier
        takeover stay logged in."""
        return await self.session(customer)

    async def close(self):
        for cust, ctx in list(getattr(self, "ctxs", {}).items()):
            try:
                await ctx.close()
            except Exception:
                pass
        self.ctxs = {}
        fx = getattr(self, "_firefox", None)
        if fx:
            try:
                await fx.close()
            except Exception:
                pass
            self._firefox = None
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()
        self._browser = self._pw = None


hub = BrowserHub()


class BrowserSession:
    """One worker's browsing. shared=True: its own tabs inside the customer's persistent profile (cookies, logins and
    passed bot checks are kept); otherwise an isolated throwaway context."""

    def __init__(self, ctx: BrowserContext, page: Page | None = None, shared: bool = False):
        self.ctx = ctx
        self.shared = shared
        self.pages: list[Page] = []
        self.page: Page | None = None
        self.last: Snapshot | None = None
        self.last_jpeg: bytes | None = None
        self.last_nav: dict = {}
        self.downloads: list[str] = []
        if shared:
            if page:
                self._adopt(page)
        else:
            ctx.on("page", self._adopt)
            for p in ctx.pages:
                self._adopt(p)

    def _adopt(self, p: Page):
        if p in self.pages:
            return
        self.pages.append(p)
        self.page = p  # follow newly opened tabs automatically
        p.on("download", lambda d: asyncio.ensure_future(self._save_download(d)))
        if self.shared:
            p.on("popup", self._adopt)

    _on_page = _adopt

    async def _save_download(self, d) -> None:
        # Tickets often arrive as PDF downloads: keep them in the customer's tickets folder.
        from .config import settings as _s
        name = f"{int(time.time())}-{re.sub(r'[^A-Za-z0-9._-]+', '_', d.suggested_filename)[:80]}"
        try:
            await d.save_as(str(_s.tickets_dir / name))
            self.downloads.append(name)
        except Exception:
            pass

    def live_pages(self) -> list[Page]:
        return [p for p in self.pages if not p.is_closed()]

    async def ensure_page(self) -> Page:
        if self.page is None or self.page.is_closed():
            live = self.live_pages()
            if live:
                self.page = live[-1]
            else:
                self._adopt(await self.ctx.new_page())
        return self.page

    async def close(self):
        try:
            if self.shared:
                for p in self.live_pages():
                    await p.close()
            else:
                await self.ctx.close()
        except Exception:
            pass

    # ---------------- observation ----------------
    async def settle(self, timeout: float = 6.0):
        p = await self.ensure_page()
        t0 = time.time()
        try:
            await p.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
        except Exception:
            pass
        try:
            await p.wait_for_load_state("networkidle", timeout=max(500, (timeout - (time.time() - t0)) * 1000))
        except Exception:
            pass
        await asyncio.sleep(0.4)
        # Deterministic wait for visible spinners/skeletons (saves model steps on slow sites).
        for _ in range(16):
            try:
                if not await p.evaluate(BUSY_JS):
                    break
            except Exception:
                break
            await asyncio.sleep(0.5)

    async def fingerprint(self) -> str:
        try:
            return await (await self.ensure_page()).evaluate(FP_JS)
        except Exception:
            return ""


    async def snapshot(self) -> Snapshot:
        p = await self.ensure_page()
        elements: list[dict] = []
        frames: dict[int, Frame] = {}
        text_parts, flags, busy = [], set(), False
        meta = {}
        next_id = 1
        for fr in p.frames:
            if fr.is_detached():
                continue
            try:
                r = await asyncio.wait_for(fr.evaluate(SNAPSHOT_JS, {"startId": next_id, "maxScan": 25000}), 8)
            except Exception:
                continue
            if fr is p.main_frame:
                meta = r
            elif not r["elements"] and len(r["text"]) < 20:
                continue
            for e in r["elements"]:
                frames[e["id"]] = fr
            elements += r["elements"]
            next_id = r["nextId"]
            if r["text"]:
                text_parts.append(r["text"] if fr is p.main_frame else f"[frame {domain_of(fr.url)}] {r['text'][:4000]}")
            flags.update(r["flags"])
            busy = busy or r["busy"]
        tabs = [f"{i}{'*' if pg is p else ''}:{(pg.url or '')[:60]}" for i, pg in enumerate(self.live_pages())]
        sy, sh, vh = meta.get("scrollY", 0), meta.get("scrollH", 0), meta.get("viewH", 900)
        snap = Snapshot(
            url=p.url, title=meta.get("title", ""), elements=elements, text="\n".join(text_parts), busy=busy,
            flags=sorted(flags), scroll=f"{sy}/{max(0, sh - vh)}px", tabs=tabs, frames=frames,
        )
        self.last = snap
        return snap

    async def blur_sensitive(self) -> None:
        p = await self.ensure_page()
        try:
            await p.evaluate("(css) => { if (!document.getElementById('__nawa_mask')) { const st = document.createElement('style'); "
                             "st.id = '__nawa_mask'; st.textContent = css; (document.head || document.documentElement).appendChild(st); } }", MASK_CSS)
        except Exception:
            pass

    async def unmask(self) -> None:
        """Before a customer takeover: remove Nawa's blur so the customer can see what they type."""
        p = await self.ensure_page()
        try:
            await p.evaluate("() => document.querySelectorAll('#__nawa_mask,#__nawa_marks').forEach(e => e.remove())")
        except Exception:
            pass

    async def screenshot(self, marks: bool = False) -> bytes:
        """Viewport JPEG with sensitive inputs blurred. marks=True overlays element ids (set-of-marks) for visual reasoning."""
        p = await self.ensure_page()
        await self.blur_sensitive()
        overlay = False
        if marks and self.last:
            boxes = [e for e in self.last.elements if e["inView"] and self.last.frames.get(e["id"]) is p.main_frame][:250]
            try:
                await p.evaluate(
                    """(boxes) => { const root = document.createElement('div'); root.id='__nawa_marks';
                    root.style.cssText='position:fixed;inset:0;pointer-events:none;z-index:2147483647';
                    for (const b of boxes) { const d=document.createElement('div');
                      d.textContent=b.id; d.style.cssText=`position:fixed;left:${b.x-b.w/2}px;top:${b.y-b.h/2}px;font:bold 10px sans-serif;color:#fff;background:#d00;padding:0 2px;border-radius:2px`;
                      root.appendChild(d);} document.body.appendChild(root); }""",
                    boxes,
                )
                overlay = True
            except Exception:
                pass
        try:
            data = await p.screenshot(type="jpeg", quality=55, timeout=10000)
        finally:
            if overlay:
                try:
                    await p.evaluate("() => document.getElementById('__nawa_marks')?.remove()")
                except Exception:
                    pass
        self.last_jpeg = data
        return data

    # ---------------- actions ----------------
    def _locator(self, eid: int):
        if not self.last or eid not in self.last.frames:
            raise ValueError(f"Element [{eid}] is not on the current snapshot. Re-read the page.")
        return self.last.frames[eid].locator(f'[data-nawa-id="{eid}"]').first

    def _elem(self, eid: int) -> dict:
        for e in self.last.elements if self.last else []:
            if e["id"] == eid:
                return e
        raise ValueError(f"Element [{eid}] not found")

    async def goto(self, url: str) -> str:
        if not re.match(r"^https?://", url):
            url = "https://" + url
        p = await self.ensure_page()
        resp, err = None, None
        for attempt in range(2):
            try:
                # ~20 s in total for a site that does not answer: then it is reported as unreachable.
                resp = await p.goto(url, wait_until="domcontentloaded", timeout=12000 if attempt == 0 else 8000)
                err = None
                break
            except Exception as e:
                err = e
                if "ERR_NAME_NOT_RESOLVED" in str(e):
                    break
                await asyncio.sleep(1)
        if err is not None:
            msg = str(err).split("\n")[0][:200]
            cause = failure_cause(msg)
            self.last_nav = {"url": url, "status": None, "error": msg, "cause": cause}
            kind = "DOMAIN DOES NOT EXIST" if cause == "dns" else "SITE UNREACHABLE"
            return f"{kind} (cause={cause}): {msg}"
        await self.settle()
        status = resp.status if resp else "?"
        try:
            h = await resp.all_headers() if resp else {}
        except Exception:
            h = {}
        self.last_nav = {"url": p.url, "status": status, "server": h.get("server", ""), "cf_ray": h.get("cf-ray", ""),
                         "cf_mitigated": h.get("cf-mitigated", ""), "title": (await p.title())[:80],
                         "cause": failure_cause("", status)}
        return f"Opened {p.url} (HTTP {status})"

    async def click(self, eid: int) -> str:
        e = self._elem(eid)
        if PAY_RE.search(e["label"] or ""):
            return ("REFUSED: this button submits a payment. Nawa never presses it; the customer does that during the "
                    "secure takeover (request_takeover reason=payment).")
        p = await self.ensure_page()
        before = p.url
        fp0 = await self.fingerprint()
        loc = self._locator(eid)
        try:
            await loc.click(timeout=5000)
        except Exception as ex1:
            try:
                await loc.click(timeout=3000, force=True)
            except Exception:
                try:
                    await loc.evaluate("el => el.click()")
                except Exception:
                    return f"Click on [{eid}] failed: {str(ex1)[:160]}"
        await self.settle(4)
        p2 = await self.ensure_page()
        moved = " Page navigated to " + p2.url if p2.url != before else ""
        tab = " (switched to new tab)" if p2 is not p else ""
        same = " WARNING: no visible change on the page after this click." if (not moved and not tab and fp0 and fp0 == await self.fingerprint()) else ""
        return f"Clicked [{eid}] \"{e['label'][:50]}\".{moved}{tab}{same}"

    async def click_xy(self, x: int, y: int) -> str:
        p = await self.ensure_page()
        label = await p.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y); const b = e && e.closest('button,a,[role=button],input'); return b ? (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().slice(0, 80) : ''; }", [x, y])
        if PAY_RE.search(label or ""):
            return "REFUSED: that point is a payment-submit button. The customer presses it during the secure takeover."
        await p.mouse.click(x, y)
        await self.settle(4)
        return f"Clicked at ({x},{y})."

    async def type(self, eid: int, text: str, submit: bool = False) -> str:
        e = self._elem(eid)
        if e["sensitive"]:
            return "REFUSED: this is a sensitive field (password/card/OTP). It requires customer takeover."
        loc = self._locator(eid)
        try:
            await loc.fill(text, timeout=5000)
        except Exception:
            try:
                await loc.click(timeout=3000)
                await (await self.ensure_page()).keyboard.type(text, delay=30)
            except Exception as ex:
                return f"Typing into [{eid}] failed: {str(ex)[:160]}"
        if submit:
            await loc.press("Enter")
        await self.settle(3)
        return f"Typed \"{text}\" into [{eid}]{' and pressed Enter' if submit else ''}."

    async def select(self, eid: int, option: str) -> str:
        loc = self._locator(eid)
        if self._elem(eid)["tag"] != "select":
            # Custom dropdown: open it, then click the visible option with that text.
            try:
                await loc.click(timeout=4000)
                await asyncio.sleep(0.6)
                page = await self.ensure_page()
                opt = page.get_by_text(option, exact=True).locator("visible=true").first
                if not await opt.count():
                    opt = page.get_by_text(option).locator("visible=true").first
                await opt.click(timeout=4000)
                await self.settle(3)
                return f"Opened custom dropdown [{eid}] and chose \"{option}\"."
            except Exception as ex:
                return f"Custom dropdown selection failed on [{eid}]: {str(ex)[:160]}. Try clicking it and then the option."
        try:
            await loc.select_option(label=option, timeout=4000)
        except Exception:
            try:
                await loc.select_option(value=option, timeout=3000)
            except Exception as ex:
                return f"Select failed on [{eid}]: {str(ex)[:160]}. If this is a custom dropdown, click it and then click the option."
        await self.settle(3)
        return f"Selected \"{option}\" in [{eid}]."

    async def press(self, key: str) -> str:
        p = await self.ensure_page()
        await p.keyboard.press(key)
        await self.settle(3)
        return f"Pressed {key}."

    async def scroll(self, direction: str = "down", eid: int | None = None) -> str:
        p = await self.ensure_page()
        if eid:
            try:
                await self._locator(eid).scroll_into_view_if_needed(timeout=3000)
                return f"Scrolled [{eid}] into view."
            except Exception as ex:
                return f"Scroll failed: {str(ex)[:120]}"
        dy = {"down": 700, "up": -700, "bottom": 100000, "top": -100000}.get(direction, 700)
        await p.mouse.wheel(0, dy)
        await asyncio.sleep(0.8)
        return f"Scrolled {direction}."

    async def back(self) -> str:
        p = await self.ensure_page()
        await p.go_back(timeout=15000)
        await self.settle()
        return f"Went back to {p.url}"

    async def switch_tab(self, index: int) -> str:
        pages = self.live_pages()
        if 0 <= index < len(pages):
            self.page = pages[index]
            await self.page.bring_to_front()
            return f"Switched to tab {index}: {self.page.url}"
        return "No such tab."

    async def wait(self, seconds: float) -> str:
        await asyncio.sleep(min(max(seconds, 0.5), 10))
        return f"Waited {seconds}s."

    # ---------------- web search (via the browser, no paid search API) ----------------
    async def search(self, query: str, limit: int = 8) -> list[dict]:
        prev = self.page
        page = await self.ctx.new_page()
        results: list[dict] = []
        try:
            await page.goto(f"https://html.duckduckgo.com/html/?q={quote_plus(query)}&kl=xa-en",
                            wait_until="domcontentloaded", timeout=20000)
            for a in (await page.query_selector_all("a.result__a"))[: limit * 2]:
                href = await a.get_attribute("href") or ""
                if "uddg=" in href:
                    href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
                if "duckduckgo.com/y.js" in href:  # ads
                    continue
                results.append({"title": (await a.inner_text()).strip(), "url": href})
        except Exception:
            pass
        if not results:
            try:
                await page.goto(f"https://www.bing.com/search?q={quote_plus(query)}&cc=SA", wait_until="domcontentloaded", timeout=20000)
                for a in (await page.query_selector_all("li.b_algo h2 a"))[:limit]:
                    href = await a.get_attribute("href") or ""
                    if "bing.com/ck/a" in href:
                        u = parse_qs(urlparse(href).query).get("u", [""])[0]
                        if u.startswith("a1"):
                            try:
                                href = base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode()
                            except Exception:
                                pass
                    title = (await a.text_content() or "").strip()
                    results.append({"title": title, "url": href})
            except Exception:
                pass
        await page.close()
        self.page = prev
        return results[:limit]


def jpeg_b64(data: bytes) -> str:
    return base64.standard_b64encode(data).decode()
