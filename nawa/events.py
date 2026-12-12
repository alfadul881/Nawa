"""Per-run event stream (server-sent events to the UI) and cancellation."""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any


class Run:
    def __init__(self, conversation_id: str, request: str):
        self.id = uuid.uuid4().hex[:12]
        self.conversation_id = conversation_id
        self.request = request
        self.events: list[dict] = []
        self.subscribers: list[asyncio.Queue] = []
        self.cancelled = False
        self.done = False
        self.started = time.time()
        self.screens: dict[str, bytes] = {}  # worker_id -> latest viewport jpeg (live view)
        self.task: asyncio.Task | None = None
        self.jobs: list[asyncio.Task] = []
        # Secure customer takeover: while set, Nawa takes no screenshots, calls no model and touches no page.
        self.takeover: dict | None = None
        self._resume: asyncio.Future | None = None
        # "Take control": the worker whose browser tab the customer wants to drive (handed over at its next step).
        self.control_request: str | None = None
        self.takeover_session = None  # the BrowserSession handed to the customer (secure in-app browser)

    async def wait_for_customer(self, info: dict, timeout_s: float) -> dict:
        """Pause until the customer says they finished (or cancelled) the sensitive step in the visible browser."""
        self.takeover = info
        self._resume = asyncio.get_running_loop().create_future()
        self.screens.clear()
        self.emit("takeover", **info)
        try:
            return await asyncio.wait_for(self._resume, timeout=timeout_s)
        except asyncio.TimeoutError:
            return {"done": False, "note": "no answer from the customer in time"}
        finally:
            self.takeover = None
            self.takeover_session = None
            self._resume = None
            self.emit("takeover_end")

    def resume(self, done: bool, note: str = "") -> bool:
        if self._resume is None or self._resume.done():
            return False
        self._resume.set_result({"done": done, "note": note[:300]})
        return True

    def emit(self, type_: str, **data: Any) -> None:
        ev = {"type": type_, "t": round(time.time() - self.started, 2), **data}
        self.events.append(ev)
        for q in list(self.subscribers):
            q.put_nowait(ev)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        for ev in self.events:
            q.put_nowait(ev)
        self.subscribers.append(q)
        return q

    def cancel(self) -> None:
        self.cancelled = True
        if self._resume is not None and not self._resume.done():
            self._resume.set_result({"done": False, "note": "stopped"})
        for j in self.jobs:
            if not j.done():
                j.cancel()
        if self.task and not self.task.done():
            self.task.cancel()


RUNS: dict[str, Run] = {}
