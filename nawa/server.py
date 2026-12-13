"""HTTP API + static UI. Run: uvicorn nawa.server:app --port 8000"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .browser import hub
from .remote import guided_stream, remote_browser
from .config import settings
from .events import RUNS, Run, conversation_runs as _conv_runs, load_run
from .orchestrator import CONVERSATIONS, handle_authorized, handle_message
from .store import get_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).parent / "static"
app = FastAPI(title="Nawa")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class ChatIn(BaseModel):
    conversation_id: str
    text: str
    customer_id: str = "default"


class AuthorizeIn(BaseModel):
    conversation_id: str
    option: dict
    request_text: str = ""
    confirm: bool = False
    customer_id: str = "default"


class MemoryIn(BaseModel):
    key: str
    value: str
    status: str = "confirmed"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/sw.js")
def service_worker():
    # Served from the root so the PWA's service worker controls the whole app.
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


@app.get("/api/conversations/{cid}/runs")
def conversation_runs(cid: str):
    # Lets a reopened app (PWA closed while Nawa worked) show the conversation and results it missed.
    return [{"run_id": r.id, "request": r.request, "done": r.done, "started": r.started} for r in _conv_runs(cid)[-20:]]


@app.get("/api/health")
def health():
    return {"ok": True, "llm_key_configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "budget_sar": settings.budget_sar, "can_take_control": settings.can_takeover, "remote_takeover": settings.remote_takeover, "spent_sar_estimated": round(get_store().total_spend_sar(), 4),
            "models": {"worker": settings.model_worker, "escalation": settings.model_escalation,
                       "planner": settings.model_planner, "synth": settings.model_synth}}


@app.post("/api/chat")
async def chat(body: ChatIn):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "empty message")
    run = Run(body.conversation_id, text, _cust(body.customer_id))
    RUNS[run.id] = run
    run.task = asyncio.create_task(handle_message(run, text))
    return {"run_id": run.id}


@app.post("/api/authorize")
async def authorize(body: AuthorizeIn):
    # Explicit, option-specific authorization from the UI button. Chat text alone never authorizes a transaction.
    if not body.confirm:
        raise HTTPException(400, "explicit confirmation required")
    run = Run(body.conversation_id, "authorize", _cust(body.customer_id))
    RUNS[run.id] = run
    run.task = asyncio.create_task(handle_authorized(run, body.option, body.request_text))
    return {"run_id": run.id}


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str):
    run = RUNS.get(run_id) or load_run(run_id)
    if not run:
        raise HTTPException(404)
    q = run.subscribe()

    async def gen():
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if ev["type"] == "done":
                    break
        finally:
            if q in run.subscribers:
                run.subscribers.remove(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/runs/{run_id}/stop")
def stop(run_id: str):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404)
    run.cancel()
    return {"stopped": True}


class ResumeIn(BaseModel):
    done: bool = True
    note: str = ""


@app.post("/api/runs/{run_id}/resume")
def resume(run_id: str, body: ResumeIn):
    # The customer finished (or abandoned) the sensitive step in the visible browser window.
    run = RUNS.get(run_id)
    if not run or not run.resume(body.done, body.note):
        raise HTTPException(409, "no takeover is waiting for this run")
    return {"resumed": True}


class ControlIn(BaseModel):
    worker: str


@app.post("/api/runs/{run_id}/control")
def take_control(run_id: str, body: ControlIn):
    # The customer wants to drive the browser tab they are watching; the worker hands it over at its next step.
    run = RUNS.get(run_id)
    if not run or run.done:
        raise HTTPException(404)
    if not settings.can_takeover:
        raise HTTPException(409, "this Nawa has no browser window you can use (Docker/headless)")
    run.control_request = body.worker
    return {"requested": True}


@app.websocket("/api/runs/{run_id}/remote")
async def remote(ws: WebSocket, run_id: str):
    # Secure in-app browser: only while this run is waiting for the customer; nothing is stored or shown to a model.
    run = RUNS.get(run_id)
    await ws.accept()
    if not run or not run.takeover or not run.takeover_session or not settings.remote_takeover:
        await ws.close(code=4404)
        return
    try:
        await remote_browser(ws, run)
    except WebSocketDisconnect:
        pass


class GuidedIn(BaseModel):
    url: str
    customer_id: str = "default"
    goal: str = ""
    provider: str = ""
    conversation_id: str = ""


@app.post("/api/guided/start")
async def guided_start(body: GuidedIn):
    # A site that refuses automated browsers: the customer browses it in a normal browser streamed into the app and
    # Nawa guides (guided.py). Only official cinema sites known to Nawa.
    from .entities import OFFICIAL_SITES
    from .guided import GUIDED, GuidedBrowser
    from .browser import domain_of
    allowed = {domain_of(u) for u in OFFICIAL_SITES.values()}
    if domain_of(body.url) not in allowed:
        raise HTTPException(400, "guided browsing is offered for known cinema sites only")
    for old in [g for g in GUIDED.values() if g.conversation_id == body.conversation_id]:
        old.close()
        GUIDED.pop(old.id, None)
    g = GuidedBrowser(body.url, body.goal, body.provider, body.conversation_id, _cust(body.customer_id))
    try:
        await g.start()
    except Exception as e:
        raise HTTPException(503, f"could not start the browser: {e}")
    GUIDED[g.id] = g
    return {"guided_id": g.id}


@app.websocket("/api/guided/{gid}/stream")
async def guided_ws(ws: WebSocket, gid: str):
    from .guided import GUIDED
    g = GUIDED.get(gid)
    await ws.accept()
    if not g or g.closed:
        await ws.close(code=4404)
        return
    try:
        await guided_stream(ws, g)
    except WebSocketDisconnect:
        pass


@app.post("/api/guided/{gid}/guide")
async def guided_guide(gid: str):
    from .guided import GUIDED, guide
    from .orchestrator import _dialect_block
    g = GUIDED.get(gid)
    if not g or g.closed:
        raise HTTPException(404)
    return await guide(g, _dialect_block())


@app.post("/api/guided/{gid}/close")
async def guided_close(gid: str):
    from .guided import GUIDED
    g = GUIDED.pop(gid, None)
    if g:
        await g.aclose()
    return {"closed": True}


@app.get("/api/greeting")
def greeting():
    from .orchestrator import customer_dialect
    ar = {"hijazi": "أهلاً! ايش تبغاني أسوي لك اليوم؟", "najdi": "هلا! وش تبي أسوي لك اليوم؟",
          "eastern": "هلا والله! شنو تبي أسوي لك اليوم؟", "southern": "يا هلا! وش تبغى أسوي لك اليوم؟",
          "msa": "أهلاً! كيف أستطيع مساعدتك اليوم؟"}
    return {"text": "Hi, I’m Nawa: movies, tickets, plans. " + ar.get(customer_dialect(), ar["hijazi"])}


@app.get("/api/takeovers")
def takeovers():
    # Lets any open Nawa tab show "Your turn" for a waiting run, even one started elsewhere or in a closed tab.
    return [{"run_id": r.id, **r.takeover} for r in RUNS.values() if r.takeover]


@app.get("/api/tickets/{name}")
def ticket(name: str):
    path = (settings.tickets_dir / name).resolve()
    if path.parent != settings.tickets_dir.resolve() or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


def _ics_escape(t: str) -> str:
    return str(t or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@app.get("/api/runs/{run_id}/calendar.ics")
def calendar(run_id: str):
    run = RUNS.get(run_id)
    b = next((e.get("booking") for e in reversed(run.events) if e["type"] == "final" and e.get("booking")), None) if run else None
    if not b or not b.get("start"):
        raise HTTPException(404, "no verified booking with a start time")
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    try:
        start = datetime.fromisoformat(b["start"][:16]).replace(tzinfo=ZoneInfo(settings.timezone))
    except ValueError:
        raise HTTPException(422, "booking start time is not machine-readable")
    end = start + timedelta(minutes=int(b.get("duration_min") or 180))
    f = lambda d: d.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")
    title = f"{b.get('film', 'Movie')} at {b.get('cinema', '')}".strip()
    body = (f"Booking reference: {b.get('reference', '')}\nSeats: {b.get('seats', '')}\nPaid: {b.get('paid', '')}\n{b.get('url', '')}")
    ics = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Nawa//Cinema//EN", "BEGIN:VEVENT",
        f"UID:{run_id}-{_ics_escape(b.get('reference', ''))}@nawa", f"DTSTAMP:{f(datetime.now(ZoneInfo('UTC')))}",
        f"DTSTART:{f(start)}", f"DTEND:{f(end)}", f"SUMMARY:{_ics_escape(title)}",
        f"LOCATION:{_ics_escape(b.get('cinema', ''))}", f"DESCRIPTION:{_ics_escape(body)}",
        "BEGIN:VALARM", "TRIGGER:-PT1H", "ACTION:DISPLAY", "DESCRIPTION:Movie in 1 hour", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR", ""])
    return Response(ics, media_type="text/calendar", headers={"Content-Disposition": 'attachment; filename="nawa-booking.ics"'})


@app.get("/api/runs/{run_id}/screen/{worker}")
def screen(run_id: str, worker: str):
    run = RUNS.get(run_id)
    if not run or worker not in run.screens:
        raise HTTPException(404)
    return Response(run.screens[worker], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/runs/{run_id}/diagnostics")
def diagnostics(run_id: str):
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404)
    return {"run_id": run.id, "request": run.request, "events": [e for e in run.events if e["type"] != "screen"]}


@app.get("/api/memory")
def memory_get():
    s = get_store()
    return {"enabled": s.memory_enabled(), "items": s.memory_all()}


@app.post("/api/memory")
def memory_set(m: MemoryIn):
    get_store().memory_set(m.key, m.value, m.status, source="customer")
    return {"ok": True}


@app.delete("/api/memory/{key}")
def memory_delete(key: str):
    get_store().memory_delete(key)
    return {"ok": True}


@app.post("/api/memory/enabled/{on}")
def memory_toggle(on: bool):
    get_store().set_memory_enabled(on)
    return {"enabled": on}


@app.get("/api/knowledge")
def knowledge():
    s = get_store()
    return {"sites": s.sites(), "lessons": s.knowledge_all()}


@app.get("/api/costs")
def costs():
    return get_store().ledger_summary()


@app.get("/api/runs")
def runs():
    return get_store().runs()


@app.post("/api/conversations/{cid}/reset")
def reset(cid: str):
    CONVERSATIONS.pop(cid, None)
    return {"ok": True}


def _cust(c: str) -> str:
    from .profiles import check_id
    try:
        return check_id(c)
    except ValueError:
        raise HTTPException(400, "invalid customer id")


@app.get("/api/profile/{customer_id}")
def profile_status(customer_id: str):
    from .profiles import status
    return status(_cust(customer_id))


@app.delete("/api/profile/{customer_id}")
async def profile_revoke(customer_id: str):
    # Customer-controlled: forget every site login/cookie Nawa kept for this customer.
    await hub.revoke(_cust(customer_id))
    return {"revoked": True}


@app.on_event("startup")
async def _profile_sealer():
    async def loop():
        while True:
            await asyncio.sleep(60)
            try:
                busy = {r.customer_id for r in RUNS.values() if not r.done}
                await hub.seal_idle(float(os.environ.get("NAWA_PROFILE_IDLE_S", "900")), busy)
            except Exception as e:  # never let sealing take the server down
                logging.getLogger("nawa").warning("profile sealing: %s", e)
    asyncio.create_task(loop())


@app.on_event("shutdown")
async def _shutdown():
    await hub.close()
