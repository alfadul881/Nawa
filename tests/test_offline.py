"""Offline engineering tests (SYNTHETIC site + scripted fake model). They verify the mechanics:
snapshot, actions, dynamic content, findings, events, learning, budget guard and secret protection.
They are NOT evidence of real-world acceptance."""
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

os.environ["NAWA_DATA_DIR"] = tempfile.mkdtemp()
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
