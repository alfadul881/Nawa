# Status: milestone 1 (browser intelligence)

Labels: Implemented · Tested offline · Tested against a real service · Independently verified · Failed · Blocked ·
Not yet implemented. Code existing ≠ capability working.

## Capabilities

| Capability | Status |
|---|---|
| Chat UI: EN/AR, RTL auto, mobile layout, live worker previews, findings stream, cards, copy/share, stop | Tested offline (synthetic run, desktop + 390px mobile screenshots) |
| Planner: language, relative dates (deterministic calendar), assumptions, task split, memory extraction | Implemented; date calendar tested offline; model behaviour **not yet tested against real model** |
| Browser worker: snapshot (incl. script-clickable divs/SVG, states, frames, tabs), click/type/select/scroll/keys/back/tabs, loading waits | Tested offline (synthetic dynamic site: cookie banner, async showtimes, seat map with sold seats) |
| Visual fallback (screenshot + id overlay) and escalation to stronger model when stuck | Implemented, not yet tested against real model |
| Web discovery: provider web-search tool (default), browser search fallback | Browser search **Failed** in real run 1; API search implemented, request shape verified on mock |
| Verified findings with evidence + partial results on timeout/failure/stop | Tested offline |
| Synthesis into recommendations/unknowns/purchase offer, deterministic fallback | Tested offline with scripted model |
| Operational knowledge: lessons saved, replayed, validated/invalidated; known-sites fed to planner | Tested offline (save); replay/validation implemented |
| Personal memory: confirmed vs inferred, view/add/delete/disable | Tested offline (store); UI implemented |
| Sensitive-field protection (no value read, typing refused, blurred screenshots) | Tested offline |
| Cost ledger + hard experiment budget + per-request budget | Tested offline; request shape verified against a mock API |
| Authorized booking preparation up to payment (explicit dialog) | Implemented, not tested on a real site |
| Secure payment/login takeover inside Nawa | Not yet implemented (customer completes via link) |
| Proactive intelligence, WhatsApp, voice | Not yet implemented (out of milestone 1 scope) |
| Docker image | Tested (built and ran in sandbox; snapshot works in container) |

## Real-world acceptance evidence

Runs happen on the founder's PC (the dev sandbox cannot reach consumer sites). Raw diagnostics live in `acceptance/`.

### Cinema run 1: 2026-12-12, commit 5b1c (first version). **Failed** acceptance (honest result, no fabrication)
* Planner: date resolved correctly (Thu 2026-12-17, ≥18:00), 4 tasks (VOX, Muvi, other cinemas, bank offers).
* VOX: **blocked**. Every load returned `net::ERR_HTTP2_PROTOCOL_ERROR` (headless Chromium rejected).
* Muvi: partial. Reached the Jeddah branch list, but ran out of steps before showtimes (slow site, repeated clicks).
* Other cinemas: guessed non-existent domains. Browser web search returned unusable Bing redirect links.
* Offers: 2 verified Muvi cashback offers (25% web/app; 25% with Tabby/Tamara, min SAR 40, valid to 2026-12-31).
* Final answer correctly said no showtimes/seats were verified and explained why. 131 s, **0.82 SAR** est.
  (61% spent on Sonnet escalations triggered by network errors).

Fixes after run 1: headed Chromium on a virtual display in Docker (no headless variant); provider web-search tool for
discovery (browser search as fallback); no escalation on network failures; unreachable/non-existent domain detection
with "don't retry" guidance; deterministic waiting for spinners; "no visible change" click verification; warnings on
repeated wait/look; lessons tagged with their domain (no more `chromewebdata`); worker actions logged to stdout.

## Cost records

| Date | What | Estimated SAR |
|---|---|---|
| 2026-12-12 | Development (no paid API calls) | 0.00 |
| 2026-12-12 | Cinema run 1 (Haiku 66 calls 0.18, Sonnet escalation 14 calls 0.50, planner+synthesis 0.14) | 0.82 |

Expected order of magnitude (estimate, to be measured): one cinema request with 2–3 workers × ~20 steps on
Haiku 5.5 plus Sonnet 5.5 planning/synthesis ≈ 0.2–0.6 SAR.

## Known limitations / defects

* Not yet validated on any real site; prompts will need tuning after the first real runs.
* Sites with strong bot protection may still reject an automated browser (VOX did in run 1). Nawa reports this as
  blocked and does not try to defeat bot protection. A native run with the founder's own Chrome is the fallback.
* Seat maps drawn on `<canvas>` rely on screenshot reasoning plus `click_xy` (weaker than DOM seats).
* Conversation history is in memory (lost on restart); memory/knowledge/ledger persist in SQLite.
* Docker builds inside the dev sandbox needed the sandbox's proxy CA (sandbox limitation, not in the Dockerfile).

## Next priorities

1. First real runs of the cinema scenario on the founder's machine, then fix what breaks (prompts, snapshot).
2. Padel and chalet scenarios; then the generalization test.
3. Secure takeover for login/payment (visible-browser handoff with model and logging suspended).
4. Measure latency and cost per scenario; tune routing and knowledge replay for faster repeat tasks.
