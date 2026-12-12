"""Deterministic seat selection check: select exact seats, verify, read the price summary, release, verify.
Used only to read totals; it never proceeds to checkout or payment."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

SEATMAP_JS = (Path(__file__).parent / "seatmap.js").read_text(encoding="utf-8")

DISMISS_JS = r"""() => {
  // Close blocking overlays (rating notices, promos) that cover the page centre. Prefer close/decline over accept.
  const el = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
  const dlg = el && el.closest('[role=dialog],[aria-modal=true],.modal,[class*=modal],[class*=Modal],[class*=dialog],[class*=popup]');
  if (!dlg) return '';
  const btns = Array.from(dlg.querySelectorAll('button,[role=button],a')).filter(b => b.offsetParent !== null);
  const pick = (re) => btns.find(b => re.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
  const b = pick(/^(close|×|x|no thanks|decline|reject|cancel|إغلاق|اغلاق|لا شكرا)$/i) || pick(/close|إغلاق/i)
         || pick(/^(ok|okay|i agree|agree|continue|got it|understood|موافق|متابعة|حسنا)$/i);
  if (b) { b.click(); return (b.innerText || b.getAttribute('aria-label') || 'button').trim().slice(0, 30); }
  return '';
}"""

HIT_JS = r"""([x, y, label]) => {
  // Is the seat itself (or something inside it) the top element at its centre? If not, say what covers it.
  const seat = document.querySelector(`[data-nawa-seat="${CSS.escape(label)}"]`);
  const top = document.elementFromPoint(x, y);
  if (!seat) return { hit: false, cover: 'seat element not found' };
  if (top && (top === seat || seat.contains(top) || top.contains(seat))) return { hit: true };
  const d = (e) => e ? (e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : '')) : 'nothing';
  return { hit: false, cover: d(top) };
}"""

DOM_CLICK_JS = r"""(label) => {
  // Fallback when a transparent layer intercepts real pointer clicks: dispatch the click sequence on the seat itself.
  const el = document.querySelector(`[data-nawa-seat="${CSS.escape(label)}"]`);
  if (!el) return false;
  const r = el.getBoundingClientRect(), o = { bubbles: true, cancelable: true, view: window, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
  for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup']) el.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, o));
  el.click();
  return true;
}"""

PRICE_RE = re.compile(r"(total|sub ?total|grand|fee|fees|tax|vat|service|booking|ticket|price|sar|ر\.س|ريال|الإجمالي|المجموع|رسوم|ضريبة|السعر)", re.I)

INCL_RE = re.compile(r"(incl\.?|including|inclusive|شامل)\s*(of\s*)?(the\s*)?(tax|vat|fees|الضريبة|ضريبة|الرسوم)", re.I)


async def _away(page) -> None:
    # Park the pointer off the map: a seat under the cursor often shows the hover colour, which looks "selected".
    try:
        await page.mouse.move(2, 2)
    except Exception:
        pass


async def _map(page, need: int = 1) -> dict:
    await _away(page)
    for _ in range(4):
        d = await page.evaluate(SEATMAP_JS, {"need": need, "index": True})
        if d.get("found"):
            return d
        await asyncio.sleep(1.2)
    return d


async def _price_lines(page) -> list[str]:
    text = await page.evaluate("() => document.body.innerText")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out = []
    for i, l in enumerate(lines):
        if PRICE_RE.search(l) and len(l) < 80:
            nxt = lines[i + 1] if i + 1 < len(lines) and len(lines[i + 1]) < 30 else ""
            out.append(f"{l} {nxt}".strip())
    return out[:25]


async def check_seats_total(page, seats: list[str], settle, release: bool = True) -> dict:
    """seats like ['E8','E9','E10']. Returns selection verification, price lines and release verification."""
    report: dict = {"requested": seats}
    for _ in range(2):
        closed = await page.evaluate(DISMISS_JS)
        if closed:
            report.setdefault("dismissed_overlays", []).append(closed)
            await asyncio.sleep(0.8)
    d = await _map(page, len(seats))
    if not d.get("found"):
        return {**report, "ok": False, "error": "seat map not found on this page"}
    idx = d.get("index") or {}
    missing = [x for x in seats if x not in idx]
    if missing:
        return {**report, "ok": False, "error": f"seats not on map: {missing}", "available_rows": d.get("rows", [])[:12]}
    bad = [x for x in seats if idx[x][2] not in ("available",)]
    if bad:
        return {**report, "ok": False, "error": f"not available: {bad}", "rows": d.get("rows", [])[:12]}
    before_price = await _price_lines(page)

    async def click_seats(names, index, force_dom=False):
        for x in names:
            if x in index:
                hit = {"hit": False, "cover": "real clicks did not register"} if force_dom else await page.evaluate(HIT_JS, [index[x][0], index[x][1], x])
                if not hit.get("hit") and not force_dom:
                    await page.keyboard.press("Escape")
                    await asyncio.sleep(0.4)
                    hit = await page.evaluate(HIT_JS, [index[x][0], index[x][1], x])
                if not hit.get("hit"):
                    report.setdefault("covered", {})[x] = hit.get("cover")
                    await page.evaluate(DOM_CLICK_JS, x)
                    report["dom_click_fallback"] = True
                    await asyncio.sleep(0.7)
                    continue
                await page.mouse.click(index[x][0], index[x][1])
                await _away(page)
                await asyncio.sleep(0.7)
                closed = await page.evaluate(DISMISS_JS)  # some sites pop a ticket-type dialog per seat
                if closed:
                    report.setdefault("dismissed_overlays", []).append(closed)

    # Select. Clicks right after an overlay closes can be lost, so re-read and retry only the seats still missing.
    cur = idx
    for attempt in range(3):
        sel_now = set((await _map(page, 1)).get("selected", [])) if attempt else set()
        todo = [x for x in seats if x not in sel_now]
        if not todo:
            break
        if attempt:
            report["select_retries"] = attempt
        await click_seats(todo, cur, force_dom=attempt >= 2)
        await settle(3)
        d2 = await _map(page, 1)
        cur = d2.get("index") or cur
        if set(seats) <= set(d2.get("selected", [])):
            break
    d2 = await _map(page, 1)
    report["selected_after_click"] = d2.get("selected", [])
    report["selection_verified"] = sorted(report["selected_after_click"]) == sorted(seats)
    report["price_summary_before"] = before_price
    report["price_summary"] = await _price_lines(page)
    report["fees_included"] = (any(INCL_RE.search(l) for l in report["price_summary"]) or None) if report["selection_verified"] else None
    if not release:  # authorized purchase: keep the verified selection for checkout
        report["ok"] = report["selection_verified"]
        report["kept_selected"] = report["selection_verified"]
        return report
    # Release: click our seats that are still selected, re-read, repeat until none of them stays selected.
    cur = d2.get("index") or cur
    left = [x for x in report["selected_after_click"] if x in seats]
    for attempt in range(4):
        if not left:
            break
        clicked = list(left)
        await click_seats(clicked, cur)
        await settle(2)
        d3 = await _map(page, 1)
        cur = d3.get("index") or cur
        left = [x for x in d3.get("selected", []) if x in seats]
        report["release_rounds"] = attempt + 1
        report.setdefault("release_log", []).append({"clicked": clicked, "still_selected": left})
        if left and await _price_lines(page) == before_price:
            report["release_note"] = "map still shows some seats selected, but the price summary is back to its pre-selection state"
            break
    d3 = await _map(page, 1)
    report["selected_after_release"] = d3.get("selected", [])
    report["price_summary_after_release"] = await _price_lines(page)
    report["released"] = not [x for x in report["selected_after_release"] if x in seats] or (
        report["price_summary_after_release"] == before_price and before_price != report["price_summary"])
    report["ok"] = report["selection_verified"]
    return report
