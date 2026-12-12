"""Deterministic location picker: many Saudi sites open with a city/cinema modal (often behind a rules notice) that
blocks everything else. Choose the customer's city there, the way a person would."""
from __future__ import annotations

import asyncio

from .entities import city_names

PICK_JS = r"""(names) => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 4 && r.height > 4 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const txt = (e) => (e.innerText || e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
  const dialogs = [...document.querySelectorAll('[role=dialog],[aria-modal=true],[class*=modal],[class*=Modal],[class*=dialog],[class*=popup]')]
    .filter(vis);
  const scopes = dialogs.length ? dialogs : [];
  const low = names.map((n) => n.toLowerCase());
  for (const d of scopes) {
    const cands = [...d.querySelectorAll('button,a,[role=button],[role=option],[role=radio],li,label,div,span')]
      .filter((e) => vis(e) && txt(e).length > 0 && txt(e).length < 70)
      .filter((e) => low.some((n) => txt(e).toLowerCase().includes(n)));
    if (cands.length) {
      // smallest matching element, then its nearest clickable ancestor
      cands.sort((a, b) => txt(a).length - txt(b).length);
      const el = cands[0].closest('button,a,[role=button],[role=option],[role=radio],label,li') || cands[0];
      el.scrollIntoView({ block: 'center' }); el.click();
      return { action: 'chose', text: txt(el).slice(0, 60) };
    }
    const agree = [...d.querySelectorAll('button,[role=button],a')].filter(vis)
      .find((b) => /^(i agree|agree|i accept|accept|ok|okay|continue|موافق|أوافق|اوافق|متابعة)$/i.test(txt(b)));
    if (agree) { agree.click(); return { action: 'agreed', text: txt(agree) }; }
  }
  return { action: 'none', dialogs: dialogs.length };
}"""

PROMPT_RE = r"select (your )?(cinema|city|location|branch)|choose (your )?(cinema|city|location|branch)|اختر (المدينة|السينما|الفرع|مدينتك)|حدد (المدينة|السينما)"


async def choose_city(page, city: str, settle) -> dict:
    names = city_names(city)
    steps = []
    for _ in range(4):
        r = await page.evaluate(PICK_JS, names)
        steps.append(r)
        if r["action"] == "none":
            break
        await asyncio.sleep(0.8)
        await settle(4)
        if r["action"] == "chose":
            break
    chose = next((s["text"] for s in steps if s["action"] == "chose"), "")
    return {"city": city, "chosen": chose, "steps": steps,
            "note": ("Location chosen. Re-open the page you needed (the site may have returned to its home page); "
                     "sessions can take several seconds to load.") if chose else "No city picker found in an open dialog."}
