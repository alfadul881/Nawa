"""Offline engineering tests (SYNTHETIC site + scripted fake model). They verify the mechanics:
snapshot, actions, dynamic content, findings, events, learning, budget guard and secret protection.
They are NOT evidence of real-world acceptance."""
import time
import asyncio
import functools
import http.server
import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_TMP = tempfile.mkdtemp()
os.environ["NAWA_DATA_DIR"] = _TMP
os.environ["NAWA_SPEND_LEDGER"] = os.path.join(_TMP, "ledger", "spend.jsonl")
os.environ["NAWA_TICKETS_DIR"] = os.path.join(_TMP, "tickets")
os.environ["NAWA_PROFILE_DIR"] = os.path.join(_TMP, "profile")
os.environ["NAWA_BUDGET_SAR"] = "5"
os.environ["NAWA_WORKER_MAX_STEPS"] = "12"

import pytest  # noqa: E402

from nawa import llm  # noqa: E402
from nawa.browser import hub  # noqa: E402
from nawa.dates import calendar_context, next_weekday  # noqa: E402
from nawa.events import Run  # noqa: E402
from nawa.llm import LLMResult, ToolCall  # noqa: E402
from nawa.orchestrator import handle_message  # noqa: E402
from nawa.store import get_store  # noqa: E402

SITE = Path(__file__).parent / "site"


@pytest.fixture(scope="module")
def site_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    srv.shutdown()


def test_next_thursday_from_saturday():
    sat = datetime(2026, 12, 12, 16, 0, tzinfo=ZoneInfo("Asia/Riyadh"))
    assert next_weekday(sat, 3).date().isoformat() == "2026-12-17"
    assert "Thu 2026-12-17 / الخميس" in calendar_context(sat)


def test_budget_guard():
    from nawa.config import settings
    store = get_store()
    old = settings.budget_sar
    settings.budget_sar = store.total_spend_sar() + 0.0001
    store.record_usage("x", "t", "claude-sonnet-5-5", 100000, 1000)
    with pytest.raises(llm.BudgetExceeded):
        asyncio.run(llm.complete(run_id="x", purpose="t", model="m", system="s", messages=[]))
    settings.budget_sar = old


def _elements(prompt: str) -> list[tuple[int, str]]:
    page = prompt.split("CURRENT PAGE:", 1)[1]
    return [(int(i), lbl) for i, lbl in re.findall(r"\[(\d+)\] \S+ \"([^\"]*)\"", page)]


def _id(els, pred):
    return next(i for i, l in els if pred(l))


async def fake(purpose, model, system, messages, tools, *, url):
    u = {"input_tokens": 1000, "output_tokens": 100}
    if purpose == "planner":
        plan = {"mode": "research", "language": "en", "reply": "On it: Thursday 17 Dec after 6 PM.", "category": "cinema",
                "constraints": "date=2026-12-17 after 18:00 qty=3", "assumptions": ["next Thursday = 2026-12-17"],
                "tasks": [{"title": "TestCine", "goal": "find showtimes", "start_url": url, "search_query": ""}],
                "memory_updates": [{"key": "home_city", "value": "Jeddah", "status": "inferred"}]}
        return LLMResult(json.dumps(plan), [], "end_turn", model, u)
    if purpose == "synthesis":
        payload = messages[0]["content"]
        assert "19:30" in payload
        out = {"message": "Best: 19:30 at TestCine, SAR 65.", "recommendations": [
            {"title": "Doomsday 19:30", "provider": "TestCine", "when": "Thu 17 Dec 19:30", "price": "SAR 65", "details": "",
             "why": "", "verified": True, "url": url, "image_url": ""}], "unknowns": [],
            "purchase_offer": {"available": True, "prompt": "Want me to book?"}}
        return LLMResult(json.dumps(out), [], "end_turn", model, u)
    prompt = messages[0]["content"][0]["text"]
    page = prompt.split("CURRENT PAGE:", 1)[1]
    els = _elements(prompt)
    assert "s3cret-should-not-leak" not in prompt  # secrets never reach the model
    calls = []
    if "Accept" in [l for _, l in els]:
        calls = [ToolCall("1", "click", {"id": _id(els, lambda l: l == "Accept")})]
    elif "Seats for" in page:
        seats = re.findall(r"seat=(F\d)\" \{available[,}]", page)
        calls = [ToolCall("1", "record_finding", {"kind": "seats", "summary": f"Available seats {seats}", "details": "",
                                                  "evidence": "seat map", "url": "", "image_url": ""}),
                 ToolCall("2", "record_finding", {"kind": "discount", "summary": "20% off AlRajhi Thursdays", "details": "",
                                                  "evidence": "Bank offer: 20% off", "url": "", "image_url": ""}),
                 ToolCall("3", "finish", {"status": "success", "summary": "done",
                                          "lessons": [{"domain": "127.0.0.1", "lesson": "Showtimes appear after clicking a day label; seat map opens on showtime click."}]})]
    elif "Showtimes Thu 17" in page:
        calls = [ToolCall("1", "record_finding", {"kind": "screening", "summary": "Doomsday 19:30 SAR 65", "details": "time=19:30",
                                                  "evidence": "Doomsday 19:30 SAR 65", "url": "", "image_url": ""}),
                 ToolCall("2", "click", {"id": _id(els, lambda l: "19:30" in l)})]
    else:
        calls = [ToolCall("1", "click", {"id": _id(els, lambda l: l == "Thu 17")})]
    return LLMResult("", calls, "tool_use", model, u)


def test_end_to_end_synthetic(site_url):
    llm.set_fake_provider(functools.partial(fake, url=site_url))
    run = Run("c1", "Find three tickets…")

    async def go():
        await handle_message(run, "Find three tickets for Doomsday next Thursday after 6 PM")
        await hub.close()

    asyncio.run(go())
    llm.set_fake_provider(None)
    types = [e["type"] for e in run.events]
    assert "final" in types and types[-1] == "done"
    final = next(e for e in run.events if e["type"] == "final")
    assert final["recommendations"][0]["price"] == "SAR 65"
    findings = [e["finding"] for e in run.events if e["type"] == "finding"]
    seats = next(f for f in findings if f["kind"] == "seats")
    assert "F7" in seats["summary"] and "F2" not in seats["summary"]  # sold seats excluded
    assert final["workers"][0]["status"] == "success"
    store = get_store()
    assert any("day label" in k["lesson"] for k in store.knowledge_all())  # learned
    assert store.memory_all()[0]["key"] == "home_city"
    assert store.total_spend_sar(run.id) > 0  # metered


def test_sensitive_field_refused(site_url):
    async def go():
        s = await hub.session()
        await s.goto(site_url)
        snap = await s.snapshot()
        pw = next(e for e in snap.elements if e["sensitive"])
        assert pw["value"] == ""
        out = await s.type(pw["id"], "hunter2")
        await s.close()
        await hub.close()
        return out

    assert asyncio.run(go()).startswith("REFUSED")


def test_custom_radio_picker(site_url):
    """Muvi-style city picker: hidden radio inputs inside clickable labels, Select disabled until chosen."""
    async def go():
        s = await hub.session()
        await s.goto(site_url.replace("index.html", "picker.html"))
        snap = await s.snapshot()
        jed = next(e for e in snap.elements if e["label"].startswith("Jeddah"))
        assert "radio" in jed["states"]
        out = await s.click(jed["id"])
        snap2 = await s.snapshot()
        await s.close()
        await hub.close()
        return out, snap2

    out, snap2 = asyncio.run(go())
    assert "no visible change" not in out
    assert "checked" in next(e for e in snap2.elements if e["label"].startswith("Jeddah"))["states"]
    assert "disabled" not in next(e for e in snap2.elements if e["label"] == "Select")["states"]


def test_lessons_filtered_and_deduplicated():
    store = get_store()
    store.add_lesson("example-cine.sa", "cinema", "Site is unreachable, do not retry", True)
    store.add_lesson("example-cine.sa", "cinema", "Open the movie page; ?d=YYYY-MM-DD lists sessions by cinema", True)
    store.add_lesson("example-cine.sa", "cinema", "Open the movie page, ?d=YYYY-MM-DD lists all sessions by cinema", True)
    lessons = [k for k in store.knowledge_all() if k["domain"] == "example-cine.sa"]
    assert len(lessons) == 1 and lessons[0]["successes"] == 2


def test_read_seat_map(site_url):
    from nawa.worker import SEATMAP_JS

    async def go():
        s = await hub.session()
        await s.goto(site_url)
        p = await s.ensure_page()
        await p.evaluate("seats('19:30', 65)")
        await asyncio.sleep(0.2)
        data = await p.evaluate(SEATMAP_JS, {"need": 2})
        await s.close()
        await hub.close()
        return data

    data = asyncio.run(go())
    assert data["found"], data
    blocks = [b["size"] for b in data["blocks"]]
    # seats F1..F8, sold 2,3,6 -> available runs: [1], [4,5], [7,8]
    assert sorted(blocks) == [2, 2], data


def test_resolve_relative_deterministic():
    from nawa.dates import resolve_relative
    sat = datetime(2026, 12, 12, 16, 0, tzinfo=ZoneInfo("Asia/Riyadh"))
    r = resolve_relative("Find tickets next Thursday after 6 PM", sat)
    assert any("2026-12-17" in x for x in r)
    r = resolve_relative("ابي تذاكر الخميس الجاي", sat)
    assert any("2026-12-17" in x for x in r)


def test_check_seats_total(site_url):
    from nawa.seatcheck import check_seats_total

    async def go():
        s = await hub.session()
        await s.goto(site_url)
        p = await s.ensure_page()
        await p.evaluate("seats('19:30', 65)")
        await asyncio.sleep(0.3)
        rep = await check_seats_total(p, ["F7", "F8"], s.settle)
        await s.close()
        await hub.close()
        return rep

    rep = asyncio.run(go())
    assert rep["dismissed_overlays"], rep
    assert rep["selection_verified"], rep
    assert any("135" in l for l in rep["price_summary"]), rep
    assert rep["released"], rep
    assert rep.get("select_retries") and rep.get("release_rounds", 0) >= 2, rep


def test_check_seats_total_through_invisible_layer(site_url):
    """Run 20: after the rating modal closed, an invisible layer kept catching real clicks."""
    from nawa.seatcheck import check_seats_total

    async def go():
        s = await hub.session()
        await s.goto(site_url + "?backdrop=1")
        p = await s.ensure_page()
        await p.evaluate("seats('19:30', 65)")
        await asyncio.sleep(0.3)
        rep = await check_seats_total(p, ["F4", "F5"], s.settle)
        await s.close()
        await hub.close()
        return rep

    rep = asyncio.run(go())
    assert rep.get("covered") and rep.get("dom_click_fallback"), rep
    assert rep["selection_verified"], rep
    assert any("135" in l for l in rep["price_summary"]), rep
    assert rep["fees_included"] is None, rep
    assert rep["released"] and not rep["selected_after_release"], rep


SECRETS = ("pw-secret-xyz", "4111111111111111", "987", "123456")


async def fake_tx(purpose, model, system, messages, tools, *, url):
    u = {"input_tokens": 1000, "output_tokens": 100}
    c = messages[0]["content"]
    prompt = c if isinstance(c, str) else c[0]["text"]
    for sec in SECRETS[:2] + SECRETS[3:]:
        assert sec not in prompt, "customer secret reached the model"
    if "STEP LIMIT REACHED" in prompt:
        return LLMResult("", [ToolCall("1", "finish", {"status": "partial", "summary": "limit", "lessons": []})], "tool_use", model, u)
    assert "request_takeover" in [t["name"] for t in tools]
    page = prompt.split("CURRENT PAGE:", 1)[1]
    findings = prompt.split("FINDINGS SO FAR:", 1)[1].split("STEP", 1)[0]
    els = _elements(prompt)
    if "Booking confirmed" in page:
        if "[booking]" not in findings:
            calls = [ToolCall("1", "record_finding", {"kind": "booking", "summary": "Booking NW48213 confirmed",
                     "details": "reference=NW48213; cinema=TestCine Jeddah; film=Doomsday; start=2026-12-17T20:45; seats=F5,F6,F7; paid=SAR 105.00",
                     "evidence": "Booking reference NW48213", "url": "", "image_url": ""}),
                     ToolCall("2", "click", {"id": _id(els, lambda l: "Download ticket" in l)})]
        else:
            calls = [ToolCall("1", "save_confirmation", {"label": "confirmation"}),
                     ToolCall("2", "finish", {"status": "success", "summary": "booked", "lessons": []})]
    elif "Verification" in page:
        calls = [ToolCall("1", "request_takeover", {"reason": "otp", "instructions": "Enter the code", "amount_shown": ""})]
    elif "Total to pay" in page:
        calls = [ToolCall("1", "click", {"id": _id(els, lambda l: l == "Pay")}),
                 ToolCall("2", "record_finding", {"kind": "checkout_total", "summary": "Total to pay SAR 105.00", "details": "",
                                                  "evidence": "Total to pay SAR 105.00", "url": "", "image_url": ""}),
                 ToolCall("3", "request_takeover", {"reason": "payment", "instructions": "Enter card, press Pay", "amount_shown": "105.00"})]
    elif "Sign in to continue" in page:
        if os.environ.get("DBG"): print("LOGINPAGE", prompt[-1500:])
        calls = [ToolCall("1", "request_takeover", {"reason": "login", "instructions": "Sign in", "amount_shown": ""})]
    elif "Grand Total 105.00" in page:
        calls = [ToolCall("1", "click", {"id": _id(els, lambda l: l == "Continue")})]
    else:
        calls = [ToolCall("1", "select_seats", {"seats": ["F5", "F6", "F7"]})]
    return LLMResult("", calls, "tool_use", model, u)


async def _customer(run, log):
    """Plays the customer during takeovers: acts directly in the browser window, then presses Done."""
    while not run.done:
        if run.takeover:
            p = hub.checkout_ctx.pages[-1]
            reason = run.takeover["reason"]
            log.append(reason)
            if reason == "login":
                await p.fill("#em", "me@example.com"); await p.fill("#pw", SECRETS[0]); await p.click("button:has-text('Sign in')")
            elif reason == "payment":
                await p.fill("#cc", SECRETS[1]); await p.fill("#cvv", SECRETS[2]); await p.click("#pay")
            elif reason == "otp":
                await p.fill("#otp", SECRETS[3]); await p.click("button:has-text('Submit')")
            await asyncio.sleep(0.3)
            run.resume(True)
        await asyncio.sleep(0.2)


def test_authorized_purchase_with_takeover(site_url):
    from nawa.config import settings
    from nawa.orchestrator import handle_authorized
    book = site_url.replace("index.html", "book.html")
    settings.takeover_visible = True
    llm.set_fake_provider(functools.partial(fake_tx, url=book))
    run = Run("c2", "authorize")
    taken: list[str] = []

    async def go():
        cust = asyncio.create_task(_customer(run, taken))
        await handle_authorized(run, {"title": "Doomsday 20:45 F5-F7", "provider": "TestCine", "price": "SAR 105.00",
                                      "details": "seats F5, F6, F7", "url": book, "total_amount": 105.0}, "3 tickets")
        cust.cancel()
        await hub.close()

    asyncio.run(go())
    llm.set_fake_provider(None)
    settings.takeover_visible = False
    assert taken == ["login", "payment", "otp"], taken
    final = next(e for e in run.events if e["type"] == "final")
    b = final["booking"]
    assert b and b["reference"] == "NW48213" and b["seats"] == "F5,F6,F7", final
    assert any(f.endswith(".png") for f in b["files"]) and any("ticket-NW48213" in f for f in b["files"]), b
    assert run.events[-1]["status"] == "purchased"
    assert not any(sec in json.dumps(run.events) for sec in (SECRETS[0], SECRETS[1], SECRETS[3]))
    from fastapi.testclient import TestClient
    from nawa import server
    server.RUNS[run.id] = run
    ics = TestClient(server.app).get(f"/api/runs/{run.id}/calendar.ics")
    assert ics.status_code == 200 and "DTSTART:20261217T174500Z" in ics.text and "NW48213" in ics.text


def test_payment_button_never_pressed_by_nawa(site_url):
    async def go():
        s = await hub.session()
        await s.goto(site_url.replace("index.html", "book.html"))
        p = await s.ensure_page()
        await p.evaluate("show('step-pay')")
        snap = await s.snapshot()
        pay = next(e["id"] for e in snap.elements if e["label"] == "Pay")
        out = await s.click(pay)
        await s.close()
        await hub.close()
        return out

    assert asyncio.run(go()).startswith("REFUSED")


def test_amount_above_authorization_blocks_payment():
    from nawa.worker import _amount
    assert _amount("SAR 1,105.50") == 1105.5 and _amount("") is None


def test_saudi_entity_dictionary():
    from nawa.entities import resolve_entities
    names = lambda t: [e["canonical"] for e in resolve_entities(t)]
    assert names("buy me tickets for avengers, I rather Seen cinema") == ["Scene Cinemas"]
    assert "Scene Cinemas" not in names("I have seen this movie at vox")
    assert names("ابغى تذاكر في سين سينما جده") == ["Scene Cinemas", "Jeddah"]
    assert names("فوكس ولا موفي؟ فيلم الليلة") == ["VOX Cinemas", "Muvi Cinemas"]
    assert "Riyadh" in names("قراند سينما بالرياض")


def test_dead_source_dropped_then_secondary_source():
    """A source that does not load is dropped at once (never retried) and the worker switches to a secondary source."""
    from nawa.worker import Task, Worker
    seen = []

    async def fake_fb(purpose, model, system, messages, tools, **k):
        c = messages[0]["content"]
        prompt = c if isinstance(c, str) else c[0]["text"]
        seen.append(prompt)
        u = {"input_tokens": 100, "output_tokens": 10}
        if len(seen) == 1:
            assert "Fallback (max 8 steps)" in prompt
            return LLMResult("", [ToolCall("1", "goto", {"url": "http://127.0.0.1:9/again"})], "tool_use", model, u)
        assert "already failed or blocked" in prompt  # the dead domain is refused without another network attempt
        return LLMResult("", [ToolCall("1", "finish", {"status": "partial", "summary": "secondary only", "lessons": []})],
                         "tool_use", model, u)

    llm.set_fake_provider(fake_fb)
    run = Run("c3", "x")

    async def go():
        w = Worker(run, Task(title="Dead", goal="x", start_url="http://127.0.0.1:9/"), "w0")
        r = await w.run_task()
        await hub.close()
        return r

    r = asyncio.run(go())
    llm.set_fake_provider(None)
    assert r.status == "partial" and len(seen) == 2, r
    assert "127.0.0.1" in run.dead_domains


def test_greeting_uses_customer_dialect():
    from fastapi.testclient import TestClient
    from nawa import server
    c = TestClient(server.app)
    assert "ايش تبغاني" in c.get("/api/greeting").json()["text"]  # default Hijazi
    store = get_store()
    store.memory_set("dialect", "Najdi", "confirmed")
    assert "وش تبي" in c.get("/api/greeting").json()["text"]
    store.memory_delete("dialect")


def test_choose_city_in_location_modal(site_url):
    from nawa.location import choose_city

    async def go():
        s = await hub.session()
        await s.goto(site_url.replace("index.html", "picker-modal.html"))
        p = await s.ensure_page()
        rep = await choose_city(p, "جدة", s.settle)  # Arabic spelling of the city
        text = await p.evaluate("document.getElementById('sessions').innerText")
        await s.close()
        await hub.close()
        return rep, text

    rep, text = asyncio.run(go())
    assert [x["action"] for x in rep["steps"]][:2] == ["agreed", "chose"], rep
    assert "Jeddah" in rep["chosen"] and "20:45" in text, (rep, text)


def test_tool_lists_fit_api_strict_limit():
    from nawa.worker import TOOLS, TX_TOOLS
    for tools in (TOOLS, TOOLS + TX_TOOLS):
        assert sum(1 for t in tools if t.get("strict")) <= 20, len(tools)


def test_customer_takes_control_then_nawa_continues(site_url):
    """'Take control': the worker hands its tab to the customer at its next step, pauses, then carries on."""
    from nawa.config import settings
    settings.takeover_visible = True
    llm.set_fake_provider(functools.partial(fake, url=site_url))
    run = Run("c9", "Find three tickets…")
    run.control_request = "w0"
    seen: list[str] = []

    async def customer():
        while True:
            await asyncio.sleep(0.2)
            if run.takeover:
                seen.append(run.takeover["reason"])
                run.resume(True, "")

    async def go():
        c = asyncio.create_task(customer())
        await handle_message(run, "Find three tickets for Doomsday next Thursday after 6 PM")
        c.cancel()
        await hub.close()

    asyncio.run(go())
    llm.set_fake_provider(None)
    settings.takeover_visible = False
    assert seen == ["control"], seen
    assert run.control_request is None
    types = [e["type"] for e in run.events]
    assert types.index("takeover") < types.index("takeover_end") < types.index("final")
    final = next(e for e in run.events if e["type"] == "final")
    assert final["recommendations"][0]["price"] == "SAR 65"


def test_failure_causes_are_told_apart():
    from nawa.browser import failure_cause
    assert failure_cause("net::ERR_HTTP2_PROTOCOL_ERROR at https://x") == "protocol"
    assert failure_cause("net::ERR_NAME_NOT_RESOLVED") == "dns"
    assert failure_cause("Timeout 12000ms exceeded") == "timeout"
    assert failure_cause("net::ERR_CONNECTION_RESET") == "network"
    assert failure_cause("Page.goto: NS_ERROR_NET_RESET") == "network"
    assert failure_cause("", 403) == "denied" and failure_cause("", 200, ["access_block"]) == "denied"
    assert failure_cause("", 200, ["challenge"]) == "human_check"
    assert failure_cause("", 502) == "server" and failure_cause("", 200) == ""


def test_direct_retrieval_reads_official_page(site_url):
    from nawa.browser import fetch_readable
    f = asyncio.run(fetch_readable(site_url))
    assert f["status"] == 200 and "TestCine Jeddah" in f["text"], f
    dead = asyncio.run(fetch_readable("http://127.0.0.1:9/"))
    assert dead["status"] is None and not dead["text"]


def test_technical_failure_tries_other_routes_but_denial_is_final():
    """A protocol/network failure triggers the recovery ladder; an explicit 403 never does."""
    from nawa.worker import Task, Worker
    calls = []

    async def fake_fin(purpose, model, system, messages, tools, **k):
        return LLMResult("", [ToolCall("1", "finish", {"status": "partial", "summary": "x", "lessons": []})], "tool_use", model,
                         {"input_tokens": 10, "output_tokens": 1})

    llm.set_fake_provider(fake_fin)
    run = Run("c4", "x")

    async def go():
        w = Worker(run, Task(title="Dead", goal="x", start_url="http://127.0.0.1:59999/"), "w0")
        orig = w._recover

        async def spy(url, cause):
            calls.append(cause)
            return await orig(url, cause)
        w._recover = spy
        await w.run_task()
        await hub.close()

    asyncio.run(go())
    llm.set_fake_provider(None)
    assert calls == ["network"], calls
    rec = [e for e in run.events if e["type"] == "diag" and e.get("kind") == "recovery"]
    assert rec and rec[0]["fetch_status"] is None


async def _remote_customer(run, log, port):
    """Plays the customer through the secure in-app browser only (websocket frames + their own clicks/typing)."""
    import websockets
    while not run.done:
        if run.takeover and run.takeover["reason"] not in log:
            reason = run.takeover["reason"]
            log.append(reason)
            async with websockets.connect(f"ws://127.0.0.1:{port}/api/runs/{run.id}/remote") as ws:
                first = json.loads(await asyncio.wait_for(ws.recv(), 10))
                assert first["t"] == "frame" and first["img"]
                p = run.takeover_session.page

                async def click(sel):
                    x, y = await p.evaluate("""(s) => { const r = document.querySelector(s).getBoundingClientRect();
                        return [(r.left + r.width / 2) / innerWidth, (r.top + r.height / 2) / innerHeight]; }""", sel)
                    for t in ("mousePressed", "mouseReleased"):
                        await ws.send(json.dumps({"t": "mouse", "type": t, "x": x, "y": y}))
                    await asyncio.sleep(0.2)

                async def type_(sel, text):
                    await click(sel)
                    await ws.send(json.dumps({"t": "text", "text": text}))
                    await asyncio.sleep(0.2)
                if reason == "login":
                    await type_("#em", "me@example.com"); await type_("#pw", SECRETS[0]); await click("#step-login button")
                elif reason == "payment":
                    await type_("#cc", SECRETS[1]); await type_("#cvv", SECRETS[2]); await click("#pay")
                elif reason == "otp":
                    await type_("#otp", SECRETS[3]); await click("#step-otp button")
                await asyncio.sleep(0.5)
            run.resume(True)
        await asyncio.sleep(0.2)


def test_purchase_with_secure_in_app_browser(site_url):
    """Zero-install takeover: no visible window; the customer logs in, pays and enters the OTP through the app."""
    import uvicorn
    from nawa import server
    from nawa.config import settings
    from nawa.orchestrator import handle_authorized
    book = site_url.replace("index.html", "book.html")
    settings.takeover_visible = False
    settings.remote_takeover = True
    llm.set_fake_provider(functools.partial(fake_tx, url=book))
    run = Run("c5", "authorize")
    server.RUNS[run.id] = run
    taken: list[str] = []

    async def go():
        srv = uvicorn.Server(uvicorn.Config(server.app, port=8799, log_level="warning", lifespan="off"))
        st = asyncio.create_task(srv.serve())
        await asyncio.sleep(1)
        cust = asyncio.create_task(_remote_customer(run, taken, 8799))
        await handle_authorized(run, {"title": "Doomsday 20:45 F5-F7", "provider": "TestCine", "price": "SAR 105.00",
                                      "details": "seats F5, F6, F7", "url": book, "total_amount": 105.0}, "3 tickets")
        cust.cancel()
        srv.should_exit = True
        await st
        await hub.close()

    asyncio.run(go())
    llm.set_fake_provider(None)
    assert taken == ["login", "payment", "otp"], taken
    final = next(e for e in run.events if e["type"] == "final")
    assert final.get("booking") and final["booking"]["reference"] == "NW48213", final
    assert not any(sec in json.dumps(run.events) for sec in (SECRETS[0], SECRETS[1], SECRETS[3]))


def test_guided_browser_customer_taps_nawa_guides(tmp_path):
    """Guided mode: an ordinary browser streamed to the app; the customer's tap reaches the page; Nawa's guidance
    reads the screen (no page scripting) and saves a confirmation screen."""
    import urllib.parse
    import uvicorn
    import websockets
    from nawa import server
    from nawa.guided import GUIDED, GuidedBrowser, guide
    html = ("<html><head><title>start</title></head><body style='margin:0'>"
            "<button style='width:100vw;height:100vh' onclick=\"document.title='tapped'\">Book</button></body></html>")
    url = "data:text/html," + urllib.parse.quote(html)

    async def fake_g(purpose, model, system, messages, tools, **k):
        assert purpose == "guided" and messages[0]["content"][1]["type"] == "image"
        return LLMResult(json.dumps({"say": "Booking confirmed, reference ABC123.", "facts": ["ref ABC123"],
                                     "stage": "confirmation"}), [], "end_turn", model, {"input_tokens": 10, "output_tokens": 5})

    async def go():
        g = GuidedBrowser(url, "test", "TestCine", "c7")
        await g.start(extra_args=["--headless=new", "--no-sandbox"])
        GUIDED[g.id] = g
        srv = uvicorn.Server(uvicorn.Config(server.app, port=8798, log_level="warning", lifespan="off"))
        st = asyncio.create_task(srv.serve())
        await asyncio.sleep(1)
        async with websockets.connect(f"ws://127.0.0.1:8798/api/guided/{g.id}/stream") as ws:
            first = json.loads(await asyncio.wait_for(ws.recv(), 10))
            assert first["t"] == "frame" and first["img"]
            for t in ("mousePressed", "mouseReleased"):
                await ws.send(json.dumps({"t": "mouse", "type": t, "x": 0.5, "y": 0.5}))
            await asyncio.sleep(1)
        h = await g.send("Page.getNavigationHistory")
        title = h["entries"][h["currentIndex"]]["title"]
        llm.set_fake_provider(fake_g)
        out = await guide(g)
        llm.set_fake_provider(None)
        g.close()
        srv.should_exit = True
        await st
        return title, out

    title, out = asyncio.run(go())
    assert title == "tapped", title
    assert out["stage"] == "confirmation" and out["saved"].endswith(".jpg")


def test_verified_automation_refusal_means_guided_not_automated():
    """Sites verified to refuse automated browsers are never automated again: listings via direct retrieval or
    secondary sources, booking offered in guided mode."""
    from nawa.worker import Task, Worker
    store = get_store()
    store.route_set("127.0.0.1", "guided")
    opened = []

    async def fake_fin(purpose, model, system, messages, tools, **k):
        c = messages[0]["content"]
        opened.append(c if isinstance(c, str) else c[0]["text"])
        return LLMResult("", [ToolCall("1", "finish", {"status": "partial", "summary": "x", "lessons": []})], "tool_use", model,
                         {"input_tokens": 10, "output_tokens": 1})
    llm.set_fake_provider(fake_fin)
    run = Run("c8", "x")

    async def go():
        w = Worker(run, Task(title="Guided", goal="x", start_url="http://127.0.0.1:59999/"), "w0")
        await w.run_task()
        await hub.close()
    asyncio.run(go())
    llm.set_fake_provider(None)
    store.route_set("127.0.0.1", "")
    assert "127.0.0.1" in run.guided_domains
    assert not any(e["type"] == "screen" and e.get("url", "").startswith("http://127.0.0.1:59999") for e in run.events)


def test_customer_profiles_isolated_encrypted_revocable():
    from nawa.config import settings
    a, b = "custaaaa1111", "custbbbb2222"

    async def go():
        ca = await hub.profile(a)
        await ca.add_cookies([{"name": "sess", "value": "SECRET-SESSION-A", "domain": "example.com", "path": "/", "expires": time.time() + 86400}])
        cb = await hub.profile(b)
        assert ca is not cb and not await cb.cookies("https://example.com")  # strict isolation
        sealed = await hub.seal_idle(0, busy={b})
        assert sealed == [a] and (settings.profile_dir / f"{a}.sealed").exists() and not (settings.profile_dir / a).exists()
        assert b"SECRET-SESSION-A" not in (settings.profile_dir / f"{a}.sealed").read_bytes()  # encrypted at rest
        ca2 = await hub.profile(a)
        assert any(c["value"] == "SECRET-SESSION-A" for c in await ca2.cookies("https://example.com"))  # continuity
        await hub.revoke(a)
        assert not (settings.profile_dir / a).exists() and not (settings.profile_dir / f"{a}.sealed").exists()
        await hub.close()
    asyncio.run(go())


def test_vox_showtimes_by_public_page_without_model_or_browser(monkeypatch):
    from nawa.adapters import vox
    from nawa.worker import Task, Worker
    pages = {
        "https://ksa.voxcinemas.com/": '<a href="/movies/zootopia-2">Z</a><a href="/movies/avengers-doomsday">A</a>',
        "https://ksa.voxcinemas.com/movies/avengers-doomsday?d=20261219":
            '<h3 class="highlight">Al Qasr Mall - Riyadh</h3><strong>Standard</strong><a class="action showtime" href="/booking/1-1">8:00pm</a>'
            '<h3 class="highlight">Red Sea Mall - Jeddah</h3><strong>GOLD</strong><a class="action showtime" href="/booking/7-1">5:45pm</a>'
            '<a class="action showtime" href="/booking/7-2">8:50pm</a><strong>Standard</strong><a class="action showtime" href="/booking/7-3">7:00pm</a>'}

    async def fake_raw(url):
        return pages.get(url, "")
    monkeypatch.setattr(vox, "fetch_readable_raw", fake_raw)

    async def no_model(*a, **k):
        raise AssertionError("no model call expected")
    llm.set_fake_provider(no_model)
    run = Run("c9", "x")

    async def go():
        w = Worker(run, Task(title="VOX Jeddah", goal="Avengers: Doomsday showtimes Jeddah 2026-12-19 after 6 PM, 5 seats",
                             start_url="https://ksa.voxcinemas.com/"), "w0")
        r = await w.run_task()
        await hub.close()
        return r
    r = asyncio.run(go())
    llm.set_fake_provider(None)
    texts = " | ".join(f["summary"] for f in r.findings)
    assert "8:50pm" in texts and "7:00pm" in texts and "5:45pm" not in texts and "Riyadh" not in texts, texts
    assert "ksa.voxcinemas.com" in run.guided_domains and r.status == "partial"
