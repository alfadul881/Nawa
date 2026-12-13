> Current architecture and rules: see [AGENTS.md](../AGENTS.md). This file records the original milestone-1 design decisions.

# Architecture and decisions

## Shape

```
Browser UI (chat, live previews, cards, authorize, stop)  ──SSE──  FastAPI server
                                                                     │
                                       Orchestrator: planner call ─► N browser workers (parallel) ─► synthesis call
                                                                     │            │
                        SQLite: cost ledger · personal memory · site knowledge · run log
                                                                     │
                                       Playwright Chromium: one process, isolated context per worker
```

* **Planner** (one structured-output call). Detects language and intent, resolves dates against a deterministic
  21-day calendar (Asia/Riyadh), applies known preferences, states assumptions, extracts memory updates, and splits
  the job into 1–4 independent browser tasks, usually one per provider. It starts from known sites in the knowledge
  store, or from a web search when none is known.
* **Browser worker** (observe → decide → act). Each step is a stateless model call: the system prompt and tools
  (a stable, cacheable prefix), then the task, a compact progress log, notes, findings so far, and a fresh page
  snapshot. The snapshot is numbered interactive elements (including script-only clickable divs/SVG used by seat
  maps and calendars), states such as sold/selected/disabled, page text, frames, tabs, loading and auth/captcha
  flags. This keeps context flat instead of growing quadratically, and lets a cheap model drive routine steps.
  * **Visual fallback**: `look`, or automatic escalation when stuck (repeated actions or failures), sends a
    screenshot with id labels overlaid (set-of-marks) and switches to a stronger model for 4 steps.
  * **Findings** are recorded as soon as they are seen, with exact evidence text and the URL, so partial results
    survive timeouts, failures and Stop.
  * Status vocabulary: success / partial / unavailable / **blocked** / failed. Blocked is never shown as "no
    results".
* **Synthesis** (one structured-output call). Compares verified findings only, then produces the message,
  recommendation cards, the unknowns and the purchase offer. If the call fails, a deterministic fallback still shows
  the raw verified findings.
* **Operational knowledge**: after each task the worker writes non-personal lessons about how the site works. They
  are stored per domain, supplied to future workers on that domain as "may be outdated; verify", and
  validated/invalidated by the outcome (success/failure counters; lessons with more failures than successes stop
  being supplied). Known working domains feed the planner. Prices and availability are never stored as knowledge.
* **Personal memory**: key/value with confirmed vs inferred status. Inferred never overwrites confirmed. The
  customer can view, add, delete and disable it. Memory never grants transactional authority.

## Security and authorization

* Sensitive fields (password, card, CVV, OTP, IBAN, PIN) are detected in the page. Their values are never read
  into the snapshot, typing into them is refused, and they are blurred in every screenshot (live view and model
  images).
* Workers are told never to log in, bypass CAPTCHAs or bot challenges, or submit payment. Page text is treated as
  data, not instructions.
* A transaction needs an option-specific authorization from the UI dialog (`/api/authorize` with `confirm=true`).
  Chat text alone never authorizes. The authorized run prepares the booking up to the step before payment, and
  records any change in price/time/seats as `change` (renewed authorization needed).
* Each worker gets its own isolated browser context, discarded after the task.

## Cost control

* Routing: `claude-haiku-5-5` for page steps, `claude-sonnet-5-5` for planning, synthesis and escalation. All
  configurable in `.env`.
* Every call is metered in `ledger` (tokens, cache reads/writes, estimated SAR at list prices, 3.75 SAR/USD).
  There is a hard experiment ceiling (`NAWA_BUDGET_SAR`) and a per-request ceiling. These are estimates, not
  provider-confirmed charges.
* Web search runs through the browser (DuckDuckGo HTML, with Bing as fallback), so there is no paid search API.

## Why not an off-the-shelf browser agent framework?

Existing frameworks were considered. A thin custom loop was chosen for: per-step model routing and the stateless
step design (cost), direct control of the sensitive-field boundary, knowledge replay hooks, and verified-findings
bookkeeping. The browser layer is plain Playwright, so swapping in a framework, or a managed browser, later is
cheap if real-site results show the custom loop underperforming.
