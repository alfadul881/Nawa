"""Secure in-app browser for customer takeover: streams the handed-over tab to the customer's Nawa app (PWA/web) and
forwards the customer's own clicks, scrolling and typing to it. No customer-side software. The stream exists only
while the run waits for the customer; frames and keystrokes are never logged, stored or sent to any model."""
from __future__ import annotations

import asyncio
import base64
import json

from fastapi import WebSocket

KEYS = {"Enter": 13, "Backspace": 8, "Tab": 9, "Escape": 27, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39,
        "ArrowDown": 40, "Delete": 46, "Home": 36, "End": 35}


async def remote_browser(ws: WebSocket, run) -> None:
    session = run.takeover_session
    page = None
    cdp = None
    frames: asyncio.Queue = asyncio.Queue(maxsize=2)

    async def attach():
        nonlocal page, cdp
        p = await session.ensure_page()  # follows popups / new tabs (e.g. a payment gateway window)
        if p is page and cdp is not None:
            return
        if cdp is not None:
            try:
                await cdp.send("Page.stopScreencast")
                await cdp.detach()
            except Exception:
                pass
        page = p
        await page.bring_to_front()
        cdp = await page.context.new_cdp_session(page)

        def on_frame(ev):
            asyncio.ensure_future(cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]}))
            if frames.full():
                try:
                    frames.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            frames.put_nowait(ev)
        cdp.on("Page.screencastFrame", on_frame)
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 70, "maxWidth": 1366, "maxHeight": 1000})

    async def pump():
        while run.takeover:
            try:
                ev = await asyncio.wait_for(frames.get(), timeout=1.0)
            except asyncio.TimeoutError:
                await attach()  # a new tab may have opened
                continue
            md = ev.get("metadata", {})
            await ws.send_text(json.dumps({"t": "frame", "w": md.get("deviceWidth"), "h": md.get("deviceHeight"),
                                           "img": ev["data"], "url": page.url[:200]}))
        await ws.send_text(json.dumps({"t": "end"}))
        await ws.close()

    async def inputs():
        while run.takeover:
            m = json.loads(await ws.receive_text())
            if cdp is None:
                continue
            vw, vh = await page.evaluate("[innerWidth, innerHeight]")
            if m["t"] == "mouse":
                x, y = m["x"] * vw, m["y"] * vh  # normalized 0..1 from the app
                base = {"x": x, "y": y, "button": "left" if m["type"] != "mouseMoved" else "none",
                        "clickCount": 1 if m["type"] != "mouseMoved" else 0}
                await cdp.send("Input.dispatchMouseEvent", {"type": m["type"], **base})
            elif m["t"] == "wheel":
                await cdp.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": m["x"] * vw, "y": m["y"] * vh,
                                                            "deltaX": m.get("dx", 0), "deltaY": m.get("dy", 0)})
            elif m["t"] == "text" and m.get("text"):
                await cdp.send("Input.insertText", {"text": m["text"][:200]})
            elif m["t"] == "key" and m.get("key") in KEYS:
                code = KEYS[m["key"]]
                k = {"key": m["key"], "code": m["key"], "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
                if m["key"] == "Enter":
                    k["text"] = "\r"
                await cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", **k})
                await cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **k})

    await attach()
    tasks = [asyncio.create_task(pump()), asyncio.create_task(inputs())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        if cdp is not None:
            try:
                await cdp.send("Page.stopScreencast")
                await cdp.detach()
            except Exception:
                pass


async def guided_stream(ws: WebSocket, g) -> None:
    """Stream a guided browser (the customer drives; see guided.py) and forward the customer's input to it."""
    frames: asyncio.Queue = asyncio.Queue(maxsize=2)

    def on_event(m):
        meth = m.get("method")
        if meth == "Page.screencastFrame":
            asyncio.ensure_future(g.send("Page.screencastFrameAck", {"sessionId": m["params"]["sessionId"]}))
            if frames.full():
                try:
                    frames.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            frames.put_nowait(m["params"])
        elif meth == "Page.frameNavigated" and not m["params"]["frame"].get("parentId"):
            asyncio.ensure_future(ws.send_text(json.dumps({"t": "nav", "url": m["params"]["frame"].get("url", "")[:200]})))
    g.listeners.append(on_event)
    await g.send("Page.startScreencast", {"format": "jpeg", "quality": 70, "maxWidth": 1280, "maxHeight": 900})

    async def pump():
        while not g.closed:
            try:
                p = await asyncio.wait_for(frames.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            await ws.send_text(json.dumps({"t": "frame", "img": p["data"], "url": g.current_url[:200]}))

    async def inputs():
        while not g.closed:
            m = json.loads(await ws.receive_text())
            vw, vh = await g.layout()
            if m["t"] == "mouse":
                await g.send("Input.dispatchMouseEvent", {"type": m["type"], "x": m["x"] * vw, "y": m["y"] * vh,
                                                          "button": "left", "clickCount": 1})
            elif m["t"] == "wheel":
                await g.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": m["x"] * vw, "y": m["y"] * vh,
                                                          "deltaX": m.get("dx", 0), "deltaY": m.get("dy", 0)})
            elif m["t"] == "text" and m.get("text"):
                await g.send("Input.insertText", {"text": m["text"][:200]})
            elif m["t"] == "key" and m.get("key") in KEYS:
                code = KEYS[m["key"]]
                k = {"key": m["key"], "code": m["key"], "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
                if m["key"] == "Enter":
                    k["text"] = "\r"
                await g.send("Input.dispatchKeyEvent", {"type": "keyDown", **k})
                await g.send("Input.dispatchKeyEvent", {"type": "keyUp", **k})
            elif m["t"] == "back":
                h = await g.send("Page.getNavigationHistory")
                if h["currentIndex"] > 0:
                    await g.send("Page.navigateToHistoryEntry", {"entryId": h["entries"][h["currentIndex"] - 1]["id"]})

    tasks = [asyncio.create_task(pump()), asyncio.create_task(inputs())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        if on_event in g.listeners:
            g.listeners.remove(on_event)
        try:
            await g.send("Page.stopScreencast", timeout=3)
        except Exception:
            pass
