"""Conversational orchestrator: understand -> plan -> run browser workers in parallel -> synthesize.

One coherent assistant to the customer; internally: a planner call, N independent browser workers with
structured handoffs (Task -> WorkerResult), and a synthesis call. No agent-to-agent chatter.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from .config import settings
from .dates import calendar_context, now_local, resolve_relative
from .events import Run
from .llm import BudgetExceeded, LLMUnavailable, complete
from .store import get_store
from .entities import dictionary_text, resolve_entities
from .browser import domain_of
from .worker import Task, Worker, WorkerResult

PERSONA = """You are Nawa (نوى), a warm, sharp, practical personal assistant for a customer in Saudi Arabia.
You speak English, Modern Standard Arabic and Saudi dialect, and mixed Arabic/English; always answer in the
customer's language and register (Saudi dialect if they write in it). Be confident and concise, occasionally light
humor. Avoid robotic phrasing, needless confirmations and repeated statements. Use known context before asking.
Distinguish the customer's current location, home city and intended destination."""

PLANNER_SYSTEM = PERSONA + """

You are the PLANNER. Decide how to handle the customer's latest message and output JSON only.

mode:
- "chat": answer directly (greetings, small talk, questions you can answer, memory questions). Put the answer in reply.
- "clarify": almost never. ONLY when two different entities are equally plausible for what the customer wrote, or a
  purchase would be wrong without the detail. Never ask for the city (use the home city from memory), the date
  (default: today/tonight, or the next sensible day), time of day (default: all remaining showtimes) or which chain
  (check the preferred one first plus the other major chains). Assume, say the assumption in one short line, start.
  Phonetic spellings are normal: "Seen" = Scene Cinemas, "فوكس" = VOX, "موفي" = Muvi (see RESOLVED NAMES and the
  dictionary). Quantity missing: check for 2 seats and say so.
- "book": the customer wants to go ahead with an option Nawa offered earlier ("yes", "go ahead", "book the 8:45 one",
  "احجزها"). book_option_index = its 0-based position in the latest "Options:" list of the conversation (-1 if none
  fits; then use "clarify" naming the options). reply = one short line saying you're opening the confirmation for
  that option. Nawa CAN book: after the customer confirms in the Authorize box, Nawa does the checkout and hands
  the customer its browser window only for login, card details and the verification code. Never say you can't book
  or pay, and never tell the customer to book it themselves.
- "research": the request needs live information from websites. reply = one short natural acknowledgement that states
  key resolved details/assumptions (e.g. the exact date), in the customer's language.

If the customer names a preferred provider, its task comes first and gets the most specific goal.
For research, create 1-5 independent browser tasks that can run in parallel, typically one per provider/website.
Cinema requests: one task per major chain operating in the city (for Jeddah: Scene, VOX, Muvi, Empire; add others you
know operate there), even when the customer prefers one (the preferred chain goes first), plus one task for bank
discounts when discounts are asked for. Never drop a chain that produced verified results before (KNOWN SITES).
(e.g. one per cinema chain, one per booking platform), plus optionally one task for discounts/offers if relevant.
Each task goal must be self-contained and specific: what to find, the resolved date (YYYY-MM-DD and weekday), time
window, city, quantity, and what to verify (prices, adjacent seat availability, fees, discounts...). Tell the task
what to do if the exact item is unavailable (e.g. record verified alternatives).
Known providers that produced verified results before (KNOWN SITES with productive_url) each get their OWN task,
with start_url = their productive_url (or the site root); do not merge them into a generic "other" task.
start_url: an official URL listed under KNOWN SITES or as "official site" in the dictionary (use it: it saves a
search), else one you are certain exists; never guess domains.
Otherwise start_url="" and give a precise search_query (e.g. "Roxy Cinemas Saudi Arabia official showtimes Jeddah").
Do not assume a movie, venue or promotion exists - tasks must verify.

Dates: resolve relative dates using the CALENDAR. "next <weekday>" = the first such weekday after today; state that
assumption in reply. Times like "after 6 PM" mean start time >= 18:00 local.

memory_updates: durable personal preferences or facts the customer revealed (e.g. favorite cinema, home area, team,
language). status "confirmed" if they stated it, "inferred" if you inferred it. Never store secrets, payment data or
one-off request details. Empty list if none."""

PLANNER_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["chat", "clarify", "research", "book"]},
        "book_option_index": {"type": "integer"},
        "language": {"type": "string"},
        "reply": {"type": "string"},
        "category": {"type": "string"},
        "constraints": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "tasks": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "goal": {"type": "string"},
                           "start_url": {"type": "string"}, "search_query": {"type": "string"}},
            "required": ["title", "goal", "start_url", "search_query"], "additionalProperties": False}},
        "memory_updates": {"type": "array", "items": {
            "type": "object",
            "properties": {"key": {"type": "string"}, "value": {"type": "string"},
                           "status": {"type": "string", "enum": ["confirmed", "inferred"]}},
            "required": ["key", "value", "status"], "additionalProperties": False}},
    },
    "required": ["mode", "book_option_index", "language", "reply", "category", "constraints", "assumptions", "tasks", "memory_updates"],
    "additionalProperties": False,
}

SYNTH_SYSTEM = PERSONA + """

You are the SYNTHESIZER. Browser workers investigated real websites. Write the customer-facing answer as JSON.
Rules:
- Use ONLY the workers' recorded findings as verified facts. A finding recorded from a provider's own page (url on
  that provider's site, evidence quoted) stays verified even if the worker's summary later doubts it; only a finding of
  kind "correction" with its own evidence overrides it. A "seats_total" finding (machine_verified) is the strongest
  evidence: those seats and that total were selected and read on the live page. Never call them unverified. Never invent prices, times, seats, discounts or availability.
- Recommend like a friend who checked everything: max 3 options, best first. Option 1 = your ONE opinionated pick
  (kind="recommended": e.g. the best seats in a well-timed show). Option 2 = the cheapest verified way to do it
  (kind="cheapest") if it differs. Option 3 only if it is a genuinely different choice (kind="alternative").
- label: the tap-to-book button text, short and concrete, in the customer's language: day, time, seats, total
  (e.g. "Sat 7:30 PM, recliners G5–G9 · 325" / "السبت 7:30م، كراسي G5–G9 · 325").
- price: as seen (with currency), or "unknown". If the page printed no currency, say so ("105.00, currency not
  printed, likely SAR"); do not present an assumed currency as seen. verified=true only if the facts on the card come from findings.
- Findings of kind "secondary" come from a public listing/aggregator because the provider's own site could not be
  used. Show them, clearly labelled with where they came from (e.g. "من موقع جداول العروض، مو من موقع Scene نفسه"),
  verified=false on cards, with the provider's booking link when known. Prices/seats from them are not confirmed.
- Quiet recovery: do not narrate failures. If the customer's PREFERRED provider could not be used, say so in ONE
  short plain line (e.g. "موقع Scene ما فتح معاي، فشفت لك البدائل" / "Scene's site wouldn't open for me, so here
  are the best alternatives"). Other providers that failed are not mentioned, except in a final "Checked:" list of
  the chains that DID answer. Never mention error codes, HTTP, blocks, timeouts, workers, tools, steps or internal
  attempts. A failed source is not the same as "no results". If the item is unavailable,
  show that the search actually happened (which sites were checked) and offer verified alternatives.
- Buy-one-get-one (BOGO) for N tickets: N//2 free and N - N//2 paid (5 tickets: pay 3, 2 free), subject to the
  offer's per-booking/monthly caps; if the caps are not stated, say the free count is unconfirmed. State it in one
  clear sentence with the resulting payable amount when the ticket price is verified.
- unknowns: at most 3 short customer-meaningful items, no technical wording; material things you could not verify (e.g. adjacent seats require login, bank discount terms).
- message: short (under ~120 words), natural, in the customer's language and dialect, this shape:
  1) one line: where/when it was checked, with key assumptions (e.g. "Scene Stars Avenue, Saturday 19 Dec, after 6 PM");
  2) **Showtimes:** all verified times in the requested window on ONE line per cinema (e.g. "6:15, 6:45, 7:30, 8:00");
  3) **My pick:** the recommended option with time, hall/format, exact seats, price per seat and total, and in a few
     words why (centered, back row, good time); a light touch of humor is welcome;
  4) **Cheapest:** the cheapest verified option in one line, if different;
  5) **Offer:** only offers usable on the options you show (same chain), with the payable result and one caveat on
     eligibility. An offer at a chain the customer cannot book here (e.g. one that could not be checked) gets at most a
     few words, only if it might change their mind;
  6) one line: "Nothing booked or held." (in the customer's language, e.g. "ما حجزت ولا مسكت شي.") and a short
     question to close in the customer's dialect (Hijazi: "ايش رأيك؟").
  Markdown bold allowed; no headings, tables or bullet walls. Do not repeat the per-option details elsewhere.
- Totals read on a seat page can exclude booking fees that a site adds later in checkout (e.g. "online handling
  fees"). Unless a finding shows the checkout/booking-summary total, say "seat-page total; online booking fees may
  be added at checkout" and put the seat-page total in total_amount.
- total_amount: the verified payable total for the customer's requested quantity as a number (e.g. 105.0), or 0 if no
  verified total exists. url: the deepest verified booking URL for that option (e.g. the seat-selection page).
  details must name the exact seats/quantity/ticket type so the purchase can follow it.
- purchase_offer.available=true when a concrete verified option could be booked; prompt = "" (the option buttons
  speak for themselves). Never say Nawa can't book or pay."""

SYNTH_SCHEMA = {
    "type": "object",
    "properties": {
        "message": {"type": "string"},
        "recommendations": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "provider": {"type": "string"}, "when": {"type": "string"},
                           "price": {"type": "string"}, "details": {"type": "string"}, "why": {"type": "string"},
                           "verified": {"type": "boolean"}, "url": {"type": "string"}, "image_url": {"type": "string"},
                           "total_amount": {"type": "number"}, "label": {"type": "string"},
                           "kind": {"type": "string", "enum": ["recommended", "cheapest", "alternative"]}},
            "required": ["title", "provider", "when", "price", "details", "why", "verified", "url", "image_url",
                         "total_amount", "label", "kind"],
            "additionalProperties": False}},
        "unknowns": {"type": "array", "items": {"type": "string"}},
        "purchase_offer": {"type": "object", "properties": {"available": {"type": "boolean"}, "prompt": {"type": "string"}},
                           "required": ["available", "prompt"], "additionalProperties": False},
    },
    "required": ["message", "recommendations", "unknowns", "purchase_offer"],
    "additionalProperties": False,
}

# conversation_id -> list of {"role": "user"|"assistant", "content": str}
CONVERSATIONS: dict[str, list[dict]] = {}
# conversation_id -> the latest recommendations offered (for "go ahead with that one")
LAST_OFFERS: dict[str, list[dict]] = {}


DIALECTS = {
    "hijazi": "Hijazi (Jeddah/Makkah). Use ايش (not وش), أبغى/تبغى (not أبي/تبي), دحين/الحين→دحين, كدا, مرة (very), "
              "زي (like), فين (where). Greeting example: أهلاً! ايش تبغاني أسوي لك اليوم؟",
    "najdi": "Najdi (Riyadh/Qassim). Use وش, أبي/تبي, الحين, مرّة. Greeting example: هلا! وش تبي أسوي لك اليوم؟",
    "eastern": "Eastern Province (Sharqawi). Use شنو/وش, أبي, الحين. Greeting example: هلا والله! شنو تبي أسوي لك اليوم؟",
    "southern": "Southern (Asir/Jazan). Friendly southern Saudi forms. Greeting example: يا هلا! وش تبغى أسوي لك اليوم؟",
    "msa": "Modern Standard Arabic. Greeting example: أهلاً! كيف أستطيع مساعدتك اليوم؟",
}


def customer_dialect() -> str:
    store = get_store()
    if store.memory_enabled():
        for m in store.memory_all():
            if m["key"].lower() in ("dialect", "arabic_dialect", "لهجة"):
                v = m["value"].lower()
                for k in DIALECTS:
                    if k in v or (k == "hijazi" and "حجاز" in v) or (k == "najdi" and "نجد" in v):
                        return k
    return settings.default_dialect if settings.default_dialect in DIALECTS else "hijazi"


def _dialect_block() -> str:
    d = customer_dialect()
    return (f"CUSTOMER ARABIC DIALECT: {DIALECTS[d]} When you reply in Arabic, write in this dialect (not another "
            "Saudi dialect). If the customer corrects your dialect, add memory_updates key=dialect.")


def _memory_block() -> str:
    store = get_store()
    if not store.memory_enabled():
        return "Personal memory is DISABLED by the customer. Do not propose memory updates."
    items = store.memory_all()
    base = f"home_city (default): {settings.home_city}"
    if not items:
        return base
    return base + "\n" + "\n".join(f"{m['key']}: {m['value']} ({m['status']})" for m in items)


def _known_sites() -> str:
    store = get_store()
    good = [s for s in store.sites() if s["successes"] > 0][:25]
    if not good:
        return "(none yet - discover via search)"
    lines = []
    for s in good:
        urls = store.productive_urls(s["domain"])
        lines.append(f"{s['domain']} [{s['category']}] ok={s['successes']} fail={s['failures']}"
                     + (f" productive_url={urls[0]}" if urls else ""))
    return "\n".join(lines)


async def handle_message(run: Run, text: str) -> None:
    t0 = time.time()
    history = CONVERSATIONS.setdefault(run.conversation_id, [])
    status, final = "failed", {}
    store = None
    try:
        store = get_store()
        now = now_local(settings.timezone)
        run.emit("status", text="Understanding your request…")
        convo = "\n".join(f"{m['role'].upper()}: {m['content'][:1500]}" for m in history[-10:]) or "(new conversation)"
        resolved = resolve_relative(text, now)
        resolved_txt = ("\nRESOLVED DATE REFERENCES (deterministic; use exactly these and state them as assumptions):\n" +
                        "\n".join(resolved)) if resolved else ""
        ents = resolve_entities(text)
        ents_txt = ("\nRESOLVED NAMES (Saudi spelling dictionary; treat as what the customer meant and say it in one short "
                    "phrase):\n" + "\n".join(f"- “{e['said']}” = {e['canonical']} ({e['kind']})" for e in ents)) if ents else ""
        planner_user = (f"CALENDAR:\n{calendar_context(now)}{resolved_txt}{ents_txt}\n\nSAUDI NAME DICTIONARY (how customers "
                        f"write providers and cities):\n{dictionary_text()}\n\n{_dialect_block()}\n\nCUSTOMER MEMORY:\n{_memory_block()}\n\n"
                        f"KNOWN SITES (operational knowledge):\n{_known_sites()}\n\n"
                        f"CONVERSATION SO FAR:\n{convo}\n\nLATEST CUSTOMER MESSAGE:\n{text}")
        pres = await complete(run_id=run.id, purpose="planner", model=settings.model_planner, system=PLANNER_SYSTEM,
                              messages=[{"role": "user", "content": planner_user}], output_schema=PLANNER_SCHEMA,
                              effort="low", max_tokens=4000)
        plan = pres.json()
        run.emit("plan", mode=plan["mode"], constraints=plan.get("constraints", ""), assumptions=plan.get("assumptions", []),
                 tasks=[t["title"] for t in plan.get("tasks", [])])
        if store.memory_enabled():
            for m in plan.get("memory_updates", [])[:5]:
                store.memory_set(m["key"], m["value"], m["status"])
                run.emit("memory", key=m["key"], value=m["value"], status=m["status"])
        history.append({"role": "user", "content": text})

        if plan["mode"] == "book":
            offers = LAST_OFFERS.get(run.conversation_id, [])
            i = plan.get("book_option_index", -1)
            opt = offers[i] if 0 <= i < len(offers) else None
            if opt and opt.get("verified") and (opt.get("total_amount") or 0) > 0:
                run.emit("authorize_request", option=opt)
                final = {"message": plan["reply"], "recommendations": [], "unknowns": [], "purchase_offer": {"available": False, "prompt": ""}}
            else:
                final = {"message": "I don't have a verified total for that option yet, so I can't book it. Want me to check it first?",
                         "recommendations": [], "unknowns": [], "purchase_offer": {"available": False, "prompt": ""}}
            history.append({"role": "assistant", "content": final["message"]})
            run.emit("final", **final)
            status = "answered"
            return
        if plan["mode"] != "research" or not plan.get("tasks"):
            final = {"message": plan["reply"], "recommendations": [], "unknowns": [], "purchase_offer": {"available": False, "prompt": ""}}
            history.append({"role": "assistant", "content": plan["reply"]})
            run.emit("final", **final)
            status = "answered"
            return

        run.emit("ack", text=plan["reply"])
        context = f"Customer request: {text}\nResolved: {plan.get('constraints', '')}\nAssumptions: {'; '.join(plan.get('assumptions', []))}"
        raw = plan["tasks"][:5]
        tasks = [Task(title=t["title"], goal=t["goal"], start_url=t["start_url"], search_query=t["search_query"],
                      context=context, category=plan.get("category", ""),
                      siblings=[o["title"] for o in raw if o is not t]) for t in raw]
        sem = asyncio.Semaphore(max(settings.max_workers, min(len(tasks), 5)))  # every provider starts at once

        workers = [Worker(run, t, f"w{i}") for i, t in enumerate(tasks)]

        async def run_one(w: Worker) -> WorkerResult:
            async with sem:
                run.emit("worker_start", worker=w.id, title=w.task.title)
                return await w.run_task()

        # Showtimes checked in the last 30 minutes answer at once (labelled with their age); workers still re-check.
        cached: list[WorkerResult] = []
        for w in workers:
            hit = get_store().showtimes_get(w.cache_key()) if w.cache_key() else None
            if hit:
                mins = max(1, round((time.time() - hit[1]) / 60))
                cached.append(WorkerResult(w.id + "c", f"{w.task.title} (checked {mins} min ago, re-checking now)", "cached",
                                           findings=[{**f, "details": f"{f.get('details', '')}; cached {mins} min ago"} for f in hit[0]]))
        jobs = [asyncio.create_task(run_one(w)) for w in workers]
        run.jobs = jobs  # cancelled with the run
        # The early-answer clock starts when the customer sent the message, not when the browsers started.
        done, pending = await asyncio.wait(jobs, timeout=max(5.0, settings.answer_after_s - (time.time() - t0)))
        if pending and not done and not cached and not any(w.res.findings for w in workers) \
                and not getattr(run, "dead_domains", None):
            # Nothing known yet at the deadline: answer as soon as the first source finishes.
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        if pending:
            # Early answer from the sources that finished (and verified findings so far); the rest keep working.
            partial = cached + [w.res for w in workers if w.res.findings or w.res.status != "failed"]
            still = [w.task.title for w, j in zip(workers, jobs) if j in pending]
            run.emit("status", text="Sharing what I have so far…")
            for w, j in zip(workers, jobs):
                if j in pending and domain_of(w.task.start_url or "") in getattr(run, "dead_domains", set()):
                    partial.append(WorkerResult(w.id, w.task.title, "blocked", summary="official site refused or did not respond"))
            early = await _synthesize(run, text, plan, partial, model=settings.model_worker, partial_note=(
                "EARLY ANSWER (it will be replaced by the final answer): keep it to 2-3 short lines, no question to the "
                "customer, no 'My pick' or Nothing-booked lines, no options to choose from yet (recommendations=[]). "
                "These sources are still being checked: " + ", ".join(still) + ". Give the best verified "
                "options so far (or say plainly what is known so far) and one short line that you're still checking "
                "those. Treat sources still running as not finished, not as failed. Results marked 'cached N min ago' "
                "are showtimes from a recent check: say so; never treat cached data as live seat availability."))
            run.emit("interim", **early)
        if pending:
            await asyncio.wait(pending)
        results = [j.result() for j in jobs if not j.cancelled() and j.exception() is None]

        run.emit("status", text="Comparing what I verified…")
        final = await _synthesize(run, text, plan, results)
        history.append({"role": "assistant", "content": final["message"] + "\nOptions: " +
                        json.dumps([{k: r.get(k, '') for k in ('label', 'title', 'when', 'price', 'url')} for r in final["recommendations"]], ensure_ascii=False)})
        LAST_OFFERS[run.conversation_id] = final.get("recommendations", [])
        final["guided"] = _guided_offers(run)
        final["workers"] = [{"title": r.title, "status": r.status, "steps": r.steps, "findings": len(r.findings),
                             "duration_s": r.duration_s, "error": r.error, "summary": r.summary} for r in results]
        run.emit("final", **final)
        status = "completed"
    except (BudgetExceeded, LLMUnavailable) as e:
        status = "blocked"
        final = {"message": f"I can't think right now: {e}", "recommendations": [], "unknowns": [],
                 "purchase_offer": {"available": False, "prompt": ""}}
        run.emit("final", **final, error=str(e))
    except asyncio.CancelledError:
        status = "cancelled"
        run.emit("final", message="Stopped. Nothing was booked or purchased.", recommendations=[], unknowns=[],
                 purchase_offer={"available": False, "prompt": ""})
    except Exception as e:
        status = "failed"
        run.emit("final", message="Something went wrong on my side while working on this. Details are in diagnostics.",
                 recommendations=[], unknowns=[], purchase_offer={"available": False, "prompt": ""},
                 error=f"{type(e).__name__}: {e}")
    finally:
        dur = round(time.time() - t0, 1)
        cost = 0.0
        try:
            store = store or get_store()
            cost = store.total_spend_sar(run.id)
            store.run_save(run.id, text, status, dur, cost, final)
        except Exception as e:  # never leave the UI waiting
            run.emit("error", text=f"{type(e).__name__}: {e}")
        run.emit("metrics", duration_s=dur, cost_sar_estimated=round(cost, 4))
        run.done = True
        run.emit("done", status=status)


def _guided_offers(run: Run) -> list[dict]:
    from .entities import OFFICIAL_SITES
    doms = getattr(run, "guided_domains", set())
    return [{"provider": p, "url": u} for p, u in OFFICIAL_SITES.items() if domain_of(u) in doms]


async def _synthesize(run: Run, text: str, plan: dict, results: list[WorkerResult], partial_note: str = "",
                      model: str | None = None) -> dict:
    payload = []
    for r in results:
        payload.append({"task": r.title, "status": r.status, "summary": r.summary, "error": r.error,
                        "sites_visited": sorted(set(r.domains))[:10], "findings": r.findings})
    guided = _guided_offers(run)
    gnote = ("\nGUIDED BOOKING AVAILABLE (these chains' sites don't allow automated browsers; the customer can open the "
             "site inside Nawa, tap through it themselves and Nawa guides them, recommends seats and saves the tickets): "
             + ", ".join(x["provider"] for x in guided) + ". Mention it in one short line for the customer's preferred chain "
             "if it is one of these, instead of saying its site wouldn't open.") if guided else ""
    user = (f"CUSTOMER REQUEST: {text}\nRESOLVED: {plan.get('constraints', '')}\nASSUMPTIONS: {plan.get('assumptions', [])}{gnote}\n"
            f"LANGUAGE: {plan.get('language', '')}\n{_dialect_block()}\n{partial_note}\n\nWORKER RESULTS:\n{json.dumps(payload, ensure_ascii=False)[:60000]}")
    try:
        res = await complete(run_id=run.id, purpose="synthesis" if not partial_note else "early_answer",
                             model=model or settings.model_synth, system=SYNTH_SYSTEM,
                             messages=[{"role": "user", "content": user}], output_schema=SYNTH_SCHEMA,
                             effort="medium", max_tokens=6000)
        return res.json()
    except (BudgetExceeded, LLMUnavailable):
        raise
    except Exception as e:
        # Deterministic fallback: never lose verified findings because synthesis failed.
        recs = [{"title": f["summary"], "provider": f.get("source", ""), "when": "", "price": "", "details": f.get("details", ""),
                 "why": "", "verified": True, "url": f.get("url", ""), "image_url": f.get("image_url", ""), "total_amount": 0}
                for r in results for f in r.findings][:8]
        return {"message": "Here is what I verified (summary step failed, showing raw verified findings).",
                "recommendations": recs, "unknowns": [f"Synthesis error: {type(e).__name__}"],
                "purchase_offer": {"available": False, "prompt": ""}}


def _kv(details: str) -> dict:
    out = {}
    for part in re.split(r";\s*", details or ""):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


async def handle_authorized(run: Run, option: dict, request_text: str) -> None:
    """The customer explicitly authorized THIS option at THIS total. Nawa selects the seats, goes through checkout,
    hands the browser to the customer for login/card/OTP (secure takeover), then verifies the booking and saves tickets."""
    t0 = time.time()
    store = get_store()
    status = "failed"
    history = CONVERSATIONS.setdefault(run.conversation_id, [])
    try:
        total = option.get("total_amount") or None
        if not total:
            m = re.search(r"\d[\d,]*(?:\.\d+)?", str(option.get("price", "")))
            total = float(m.group(0).replace(",", "")) if m else None
        if not settings.can_takeover:
            msg = ("I can't complete a purchase from this Nawa instance: paying needs a browser window you can type into "
                   "(start Nawa with run-native.ps1). Nothing was booked.")
            run.emit("final", message=msg, recommendations=[], unknowns=[], purchase_offer={"available": False, "prompt": ""})
            status = "blocked"
            return
        run.emit("ack", text=f"Authorized: booking “{option.get('title', '')}” for up to {total if total else option.get('price', '')}. "
                             "I'll handle the steps and hand you the browser only for login, card details and the code.")
        goal = (f"AUTHORIZED PURCHASE. Option: {json.dumps({k: option.get(k) for k in ('title', 'provider', 'when', 'price', 'details', 'url')}, ensure_ascii=False)}. "
                f"Authorized payable total: {total if total else 'as shown in the option'}. Original request: {request_text}. "
                "Book exactly this option following the AUTHORIZED PURCHASE MODE rules, verify the booking on the site and save "
                "the confirmation and tickets. Then finish.")
        w = Worker(run, Task(title="Booking", goal=goal, start_url=option.get("url", ""), context=request_text,
                             category="cinema", mode="transaction", authorized_total=total, timeout_s=2400), "tx")
        run.emit("worker_start", worker="tx", title="Booking")
        r = await w.run_task()
        bookings = [f for f in r.findings if f["kind"] == "booking" and _kv(f.get("details", "")).get("reference")]
        changes = [f for f in r.findings if f["kind"] == "change"]
        failed = [f for f in r.findings if f["kind"] == "payment_failed"]
        files = list(w.saved_files)
        booking = None
        if bookings:
            kv = _kv(bookings[-1]["details"])
            booking = {**kv, "summary": bookings[-1]["summary"], "evidence": bookings[-1].get("evidence", ""),
                       "url": bookings[-1].get("url", ""), "files": files, "run_id": run.id}
            msg = (f"Booked. Reference **{kv.get('reference')}**: {kv.get('film', '')} at {kv.get('cinema', '')}, "
                   f"{kv.get('start', '').replace('T', ' ')}, seats {kv.get('seats', '')}, paid {kv.get('paid', '')}. "
                   "I verified this on the site's confirmation page" + (" and saved your tickets." if files else "."))
            status = "purchased"
        elif changes:
            msg = ("I stopped before payment because the terms changed: " + "; ".join(c["summary"].rstrip(". ") for c in changes)[:400] +
                   ". Nothing was charged. Authorize again if the new terms are fine.")
            status = "changed"
        elif getattr(w, "declined", "") == "payment":
            msg = ("You stopped at the payment page, so nothing was paid: the site shows no booking. Seats held at "
                   "checkout are released by the site after a few minutes.")
            status = "not_paid"
        elif getattr(w, "declined", ""):
            msg = f"You stopped at the {w.declined} step, so I didn't continue. Nothing was booked or paid."
            status = "stopped_by_customer"
        elif failed:
            why = re.sub(r"^(payment (not completed|failed)[:.]?\s*)", "", failed[-1]["summary"], flags=re.I).rstrip(". ")
            msg = f"The payment didn't go through: {why[:300]}. The site confirmed no booking."
            status = "payment_failed"
        elif not r.findings and r.steps <= 1 and not any(e["type"] == "takeover" for e in run.events):
            msg = ("Something went wrong on my side before I touched the booking: nothing was selected, held or "
                   "charged. You can authorize again.")
            status = "failed"
        else:
            msg = ("I couldn't confirm a booking. " + (r.summary[:400] if r.summary else "") +
                   " If you paid, check your email or the site's bookings page; I saw no confirmation.")
            status = "unconfirmed"
        run.emit("final", message=msg, booking=booking, recommendations=[{
            "title": f["summary"], "provider": f.get("source", ""), "when": "", "price": "", "details": f.get("details", ""),
            "why": f.get("kind", ""), "verified": True, "url": f.get("url", ""), "image_url": "", "total_amount": 0}
            for f in r.findings if f["kind"] in ("checkout_total", "change", "payment_failed")][:4],
            unknowns=[], purchase_offer={"available": False, "prompt": ""})
        history.append({"role": "assistant", "content": msg})
    except asyncio.CancelledError:
        status = "cancelled"
        run.emit("final", message="Stopped. I didn't press anything that pays; check the site if you had already paid.",
                 recommendations=[], unknowns=[], purchase_offer={"available": False, "prompt": ""})
    except (BudgetExceeded, LLMUnavailable) as e:
        status = "blocked"
        run.emit("final", message=f"I can't continue right now: {e}", recommendations=[], unknowns=[],
                 purchase_offer={"available": False, "prompt": ""})
    finally:
        cost = store.total_spend_sar(run.id)
        run.emit("metrics", duration_s=round(time.time() - t0, 1), cost_sar_estimated=round(cost, 4))
        run.done = True
        run.emit("done", status=status)
        store.run_save(run.id, "AUTHORIZE " + option.get("title", ""), status, time.time() - t0, cost, option)
