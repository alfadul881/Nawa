"""Conversational orchestrator: understand -> plan -> run browser workers in parallel -> synthesize.

One coherent assistant to the customer; internally: a planner call, N independent browser workers with
structured handoffs (Task -> WorkerResult), and a synthesis call. No agent-to-agent chatter.
"""
from __future__ import annotations

import asyncio
import json
import time

from .config import settings
from .dates import calendar_context, now_local, resolve_relative
from .events import Run
from .llm import BudgetExceeded, LLMUnavailable, complete
from .store import get_store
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
- "clarify": ONLY if a missing detail materially changes the outcome and cannot be reasonably assumed. One short question.
- "research": the request needs live information from websites. reply = one short natural acknowledgement that states
  key resolved details/assumptions (e.g. the exact date), in the customer's language.

For research, create 1-4 independent browser tasks that can run in parallel, typically one per provider/website
(e.g. one per cinema chain, one per booking platform), plus optionally one task for discounts/offers if relevant.
Each task goal must be self-contained and specific: what to find, the resolved date (YYYY-MM-DD and weekday), time
window, city, quantity, and what to verify (prices, adjacent seat availability, fees, discounts...). Tell the task
what to do if the exact item is unavailable (e.g. record verified alternatives).
Known providers that produced verified results before (KNOWN SITES with productive_url) each get their OWN task,
with start_url = their productive_url (or the site root); do not merge them into a generic "other" task.
start_url: only an official URL you are confident exists (or one listed under KNOWN SITES); never guess domains.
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
        "mode": {"type": "string", "enum": ["chat", "clarify", "research"]},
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
    "required": ["mode", "language", "reply", "category", "constraints", "assumptions", "tasks", "memory_updates"],
    "additionalProperties": False,
}

SYNTH_SYSTEM = PERSONA + """

You are the SYNTHESIZER. Browser workers investigated real websites. Write the customer-facing answer as JSON.
Rules:
- Use ONLY the workers' recorded findings as verified facts. A finding recorded from a provider's own page (url on
  that provider's site, evidence quoted) stays verified even if the worker's summary later doubts it; only a finding of
  kind "correction" with its own evidence overrides it. A "seats_total" finding (machine_verified) is the strongest
  evidence: those seats and that total were selected and read on the live page. Never call them unverified. Never invent prices, times, seats, discounts or availability.
- Compare the verified options against the request and recommend the best ones (max 5 cards), best first.
- price: as seen (with currency), or "unknown". If the page printed no currency, say so ("105.00, currency not
  printed, likely SAR"); do not present an assumed currency as seen. verified=true only if the facts on the card come from findings.
- If a worker was blocked or failed, say so plainly (that is not the same as "no results"). If the item is unavailable,
  show that the search actually happened (which sites were checked) and offer verified alternatives.
- unknowns: material things you could not verify (e.g. adjacent seats require login, bank discount terms).
- message: short, natural, in the customer's language; lead with the answer; mention key assumptions once.
  Markdown allowed. Do not repeat every card detail in the message.
- purchase_offer.available=true when a concrete option could be booked; prompt = one line offering to proceed,
  noting that payment requires their explicit authorization."""

SYNTH_SCHEMA = {
    "type": "object",
    "properties": {
        "message": {"type": "string"},
        "recommendations": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "provider": {"type": "string"}, "when": {"type": "string"},
                           "price": {"type": "string"}, "details": {"type": "string"}, "why": {"type": "string"},
                           "verified": {"type": "boolean"}, "url": {"type": "string"}, "image_url": {"type": "string"}},
            "required": ["title", "provider", "when", "price", "details", "why", "verified", "url", "image_url"],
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
        planner_user = (f"CALENDAR:\n{calendar_context(now)}{resolved_txt}\n\nCUSTOMER MEMORY:\n{_memory_block()}\n\n"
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

        if plan["mode"] != "research" or not plan.get("tasks"):
            final = {"message": plan["reply"], "recommendations": [], "unknowns": [], "purchase_offer": {"available": False, "prompt": ""}}
            history.append({"role": "assistant", "content": plan["reply"]})
            run.emit("final", **final)
            status = "answered"
            return

        run.emit("ack", text=plan["reply"])
        context = f"Customer request: {text}\nResolved: {plan.get('constraints', '')}\nAssumptions: {'; '.join(plan.get('assumptions', []))}"
        raw = plan["tasks"][:4]
        tasks = [Task(title=t["title"], goal=t["goal"], start_url=t["start_url"], search_query=t["search_query"],
                      context=context, category=plan.get("category", ""),
                      siblings=[o["title"] for o in raw if o is not t]) for t in raw]
        sem = asyncio.Semaphore(settings.max_workers)

        async def run_one(i: int, t: Task) -> WorkerResult:
            async with sem:
                run.emit("worker_start", worker=f"w{i}", title=t.title)
                return await Worker(run, t, f"w{i}").run_task()

        results = await asyncio.gather(*(run_one(i, t) for i, t in enumerate(tasks)), return_exceptions=True)
        results = [r for r in results if isinstance(r, WorkerResult)]

        run.emit("status", text="Comparing what I verified…")
        final = await _synthesize(run, text, plan, results)
        history.append({"role": "assistant", "content": final["message"] + "\nOptions: " +
                        json.dumps([{k: r[k] for k in ('title', 'when', 'price', 'url')} for r in final["recommendations"]], ensure_ascii=False)})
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


async def _synthesize(run: Run, text: str, plan: dict, results: list[WorkerResult]) -> dict:
    payload = []
    for r in results:
        payload.append({"task": r.title, "status": r.status, "summary": r.summary, "error": r.error,
                        "sites_visited": sorted(set(r.domains))[:10], "findings": r.findings})
    user = (f"CUSTOMER REQUEST: {text}\nRESOLVED: {plan.get('constraints', '')}\nASSUMPTIONS: {plan.get('assumptions', [])}\n"
            f"LANGUAGE: {plan.get('language', '')}\n\nWORKER RESULTS:\n{json.dumps(payload, ensure_ascii=False)[:60000]}")
    try:
        res = await complete(run_id=run.id, purpose="synthesis", model=settings.model_synth, system=SYNTH_SYSTEM,
                             messages=[{"role": "user", "content": user}], output_schema=SYNTH_SCHEMA,
                             effort="medium", max_tokens=6000)
        return res.json()
    except (BudgetExceeded, LLMUnavailable):
        raise
    except Exception as e:
        # Deterministic fallback: never lose verified findings because synthesis failed.
        recs = [{"title": f["summary"], "provider": f.get("source", ""), "when": "", "price": "", "details": f.get("details", ""),
                 "why": "", "verified": True, "url": f.get("url", ""), "image_url": f.get("image_url", "")}
                for r in results for f in r.findings][:8]
        return {"message": "Here is what I verified (summary step failed, showing raw verified findings).",
                "recommendations": recs, "unknowns": [f"Synthesis error: {type(e).__name__}"],
                "purchase_offer": {"available": False, "prompt": ""}}


async def handle_authorized(run: Run, option: dict, request_text: str) -> None:
    """Customer explicitly authorized proceeding with one option. Nawa prepares the booking up to the payment step
    and stops: payment needs secure customer takeover (not yet implemented in milestone 1)."""
    t0 = time.time()
    store = get_store()
    status = "failed"
    try:
        run.emit("ack", text=f"Authorized: preparing “{option.get('title', '')}”. I'll stop before payment.")
        goal = (f"The customer AUTHORIZED preparing this booking: {json.dumps(option, ensure_ascii=False)}. "
                f"Original request: {request_text}. Open the booking flow for exactly this option, choose the requested "
                "quantity/seats (adjacent seats if requested), and proceed until the step right BEFORE payment or login. "
                "Record the final itemized total, fees, selected seats and any conditions shown. If details changed "
                "(price, time, seats) record that clearly as kind=change. Never enter credentials or payment data. Then finish.")
        w = Worker(run, Task(title="Prepare booking", goal=goal, start_url=option.get("url", ""), context=request_text), "tx")
        run.emit("worker_start", worker="tx", title="Prepare booking")
        r = await w.run_task()
        changed = [f for f in r.findings if f["kind"] == "change"]
        msg = ("I prepared the booking up to the payment step." if r.status in ("success", "partial")
               else "I couldn't prepare the booking automatically.")
        if changed:
            msg += " Note: some details changed from what you authorized, so I need your renewed approval."
        msg += (" Payment needs you to enter card details/OTP yourself; secure in-app takeover isn't built yet, "
                "so open the link to finish (nothing has been charged).")
        run.emit("final", message=msg, recommendations=[{
            "title": f["summary"], "provider": f.get("source", ""), "when": "", "price": "", "details": f.get("details", ""),
            "why": f.get("kind", ""), "verified": True, "url": f.get("url", ""), "image_url": ""} for f in r.findings][:6],
            unknowns=[r.summary] if r.summary else [], purchase_offer={"available": False, "prompt": ""})
        status = "prepared" if r.status in ("success", "partial") else r.status
    except asyncio.CancelledError:
        status = "cancelled"
        run.emit("final", message="Stopped. Nothing was booked or purchased.", recommendations=[], unknowns=[],
                 purchase_offer={"available": False, "prompt": ""})
    finally:
        cost = store.total_spend_sar(run.id)
        run.emit("metrics", duration_s=round(time.time() - t0, 1), cost_sar_estimated=round(cost, 4))
        run.done = True
        run.emit("done", status=status)
        store.run_save(run.id, "AUTHORIZE " + option.get("title", ""), status, time.time() - t0, cost, option)
