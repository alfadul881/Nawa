"""HTTP API + static UI. Run: uvicorn nawa.server:app --port 8000"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .browser import hub
from .config import settings
from .events import RUNS, Run
from .orchestrator import CONVERSATIONS, handle_authorized, handle_message
from .store import get_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = Path(__file__).parent / "static"
app = FastAPI(title="Nawa")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class ChatIn(BaseModel):
    conversation_id: str
    text: str


class AuthorizeIn(BaseModel):
    conversation_id: str
    option: dict
    request_text: str = ""
    confirm: bool = False


class MemoryIn(BaseModel):
    key: str
    value: str
    status: str = "confirmed"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    return {"ok": True, "llm_key_configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "budget_sar": settings.budget_sar, "spent_sar_estimated": round(get_store().total_spend_sar(), 4),
            "models": {"worker": settings.model_worker, "escalation": settings.model_escalation,
                       "planner": settings.model_planner, "synth": settings.model_synth}}


@app.post("/api/chat")
async def chat(body: ChatIn):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "empty message")
    run = Run(body.conversation_id, text)
    RUNS[run.id] = run
    run.task = asyncio.create_task(handle_message(run, text))
    return {"run_id": run.id}


@app.post("/api/authorize")
async def authorize(body: AuthorizeIn):
    # Explicit, option-specific authorization from the UI button. Chat text alone never authorizes a transaction.
    if not body.confirm:
        raise HTTPException(400, "explicit confirmation required")
    run = Run(body.conversation_id, "authorize")
    RUNS[run.id] = run
    run.task = asyncio.create_task(handle_authorized(run, body.option, body.request_text))
    return {"run_id": run.id}


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str):
    run = RUNS.get(run_id)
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


@app.on_event("shutdown")
async def _shutdown():
    await hub.close()
