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
        if self.task and not self.task.done():
            self.task.cancel()


RUNS: dict[str, Run] = {}
