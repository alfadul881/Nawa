"""Guided browsing for sites that refuse automated browsers (found by root-cause diagnosis: VOX/Akamai,
Scene/Cloudflare). Nawa starts an ordinary browser (no automation flags, no page scripting), streams it into the Nawa
app, and the CUSTOMER browses and taps; Nawa only watches the screen the customer sees and tells them what to tap.
Nothing here hides or fakes anything: a person is doing the browsing, which is what these sites allow.

Only the Page and Input protocol domains are used (screencast, the customer's own clicks/typing, screenshots for
Nawa's guidance); no scripts are run in the site's pages."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import platform
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid

from .config import settings


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _chrome_exe() -> str:
    if settings.chrome_path:
        return settings.chrome_path
    if platform.system() == "Windows":
        for p in (r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                  r"%LocalAppData%\Google\Chrome\Application\chrome.exe"):
            p = os.path.expandvars(p)
            if os.path.exists(p):
                return p
    for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if os.path.exists(p):
            return p
    import glob
    hits = sorted(glob.glob(os.path.join(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers"), "chromium-*", "chrome-linux*", "chrome")))
    hits += sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
    if hits:
        return hits[-1]
    raise RuntimeError("no Chrome/Chromium found for guided browsing")


class GuidedBrowser:
    def __init__(self, url: str, goal: str, provider: str = "", conversation_id: str = "", customer_id: str = "default"):
        self.customer_id = customer_id
        self.id = uuid.uuid4().hex[:12]
        self.url, self.goal, self.provider, self.conversation_id = url, goal, provider, conversation_id
        self.proc: subprocess.Popen | None = None
        self.ws = None
        self._n = 0
        self._pending: dict[int, asyncio.Future] = {}
        self.listeners: list = []
        self.current_url = url
        self.title = ""
        self.started = time.time()
        self.guidance: list[str] = []
        self.closed = False
        self._reader: asyncio.Task | None = None

    async def start(self, extra_args: list[str] | None = None):
        import websockets
        port = _free_port()
        from .profiles import check_id
        prof = settings.profile_dir / f"{check_id(self.customer_id)}-guided"
        prof.mkdir(parents=True, exist_ok=True)
        args = [_chrome_exe(), f"--user-data-dir={prof.resolve()}", f"--remote-debugging-port={port}",
                "--no-first-run", "--no-default-browser-check", "--window-size=1280,900", "--lang=en-US"]
        if os.path.exists("/.dockerenv") or os.environ.get("NAWA_GUIDED_NO_SANDBOX"):
            args.append("--no-sandbox")
        args += (extra_args or []) + [self.url]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        target = None
        for _ in range(60):
            await asyncio.sleep(0.25)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
                    pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
                if pages:
                    target = pages[0]
                    break
            except Exception:
                pass
        if not target:
            self.close()
            raise RuntimeError("guided browser did not start")
        self.ws = await websockets.connect(target["webSocketDebuggerUrl"], max_size=20_000_000)
        self._reader = asyncio.create_task(self._read())
        await self.send("Page.enable")  # navigation events only; no Runtime/DOM scripting in the site

    async def _read(self):
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if "id" in m and m["id"] in self._pending:
                    f = self._pending.pop(m["id"])
                    if not f.done():
                        f.set_result(m)
                    continue
                meth = m.get("method", "")
                if meth == "Page.frameNavigated" and not m["params"]["frame"].get("parentId"):
                    self.current_url = m["params"]["frame"].get("url", self.current_url)
                for cb in list(self.listeners):
                    try:
                        cb(m)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            self.closed = True

    async def send(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        self._n += 1
        f = asyncio.get_running_loop().create_future()
        self._pending[self._n] = f
        await self.ws.send(json.dumps({"id": self._n, "method": method, "params": params or {}}))
        m = await asyncio.wait_for(f, timeout)
        if "error" in m:
            raise RuntimeError(m["error"].get("message", "cdp error"))
        return m.get("result", {})

    async def screenshot(self) -> bytes:
        r = await self.send("Page.captureScreenshot", {"format": "jpeg", "quality": 70})
        return base64.b64decode(r["data"])

    async def layout(self) -> tuple[float, float]:
        r = await self.send("Page.getLayoutMetrics")
        v = r.get("cssVisualViewport") or r.get("layoutViewport", {})
        return float(v.get("clientWidth", 1280)), float(v.get("clientHeight", 900))

    async def aclose(self):
        self.closed = True
        try:
            if self.ws:
                await self.ws.close()
        except Exception:
            pass
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def close(self):
        self.closed = True
        try:
            if self.ws:
                asyncio.ensure_future(self.ws.close())
        except Exception:
            pass
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


GUIDED: dict[str, GuidedBrowser] = {}

GUIDE_SYSTEM = """You are Nawa, guiding a customer who is browsing a cinema website themselves (the site does not allow
automated browsers, so the customer taps and Nawa advises). You see a screenshot of what they see. Reply with JSON:
say = ONE or two short sentences in the customer's language/dialect telling them exactly what to tap or check next to
reach their goal (e.g. "اضغط على السبت 19 ثم 7:30م"), or what you see (showtimes, seat zones and prices, adjacent free
seats, offers, totals and fees). Recommend specific seats when a seat map is visible (centered, together). Never ask
them to type card details anywhere except the site's own payment form, never say you will click for them. For cookie
banners, tell them to choose the option that declines non-essential cookies (e.g. "Reject"/"Necessary only") when offered.
facts = list of facts visible on screen that matter to the goal (times, prices, seats, totals, fees, booking reference).
stage = one of browsing, showtimes, seat_map, checkout, payment, confirmation, blocked."""

GUIDE_SCHEMA = {"type": "object", "properties": {
    "say": {"type": "string"}, "facts": {"type": "array", "items": {"type": "string"}},
    "stage": {"type": "string", "enum": ["browsing", "showtimes", "seat_map", "checkout", "payment", "confirmation", "blocked"]}},
    "required": ["say", "facts", "stage"], "additionalProperties": False}


async def guide(g: GuidedBrowser, dialect_block: str = "") -> dict:
    """Look at the customer's screen once and say what to do next (fast model, one image)."""
    from .browser import jpeg_b64
    from .llm import complete
    img = await g.screenshot()
    res = await complete(run_id="guided-" + g.id, purpose="guided", model=settings.model_worker, system=GUIDE_SYSTEM,
                         messages=[{"role": "user", "content": [
                             {"type": "text", "text": f"Customer goal: {g.goal}\nSite: {g.provider} {g.current_url}\n{dialect_block}\n"
                                                      f"What you said before: {' | '.join(g.guidance[-3:])}"},
                             {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": jpeg_b64(img)}}]}],
                         output_schema=GUIDE_SCHEMA, max_tokens=600)
    out = json.loads(res.text)
    g.guidance.append(out["say"])
    if out["stage"] == "confirmation":
        settings.tickets_dir.mkdir(parents=True, exist_ok=True)
        name = f"guided-{g.id}-confirmation-{len(g.guidance)}.jpg"
        (settings.tickets_dir / name).write_bytes(img)
        out["saved"] = name
    return out
