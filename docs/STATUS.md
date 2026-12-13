# Status: Nawa Challenger handover checkpoint (2026-12-13)

Labels: Implemented · Tested offline · Tested against real service · Verified · Failed · Blocked · Not yet implemented.
Sections from "Status: milestone 1" downward are the earlier history; this section is current.

## Completed functionality (cinema track)

| Capability | Status | Evidence |
|---|---|---|
| Natural requests EN/AR/dialect, entity dictionary (Seen→Scene…), assumptions stated, dialect per customer (Hijazi default) | Tested against real service | acceptance/ux1–ux4 |
| Parallel per-provider investigation, early answer ~30–45 s, final 2.5–4.5 min | Tested against real service | ux2 181 s, ux3 169 s, ux4 216 s |
| UX: one rolling progress card, live browser panel (Stop, Take control), short opinionated answer, tap-to-book buttons, quiet recovery, dev toggle | Tested against real service | ux1–ux4 screenshots |
| Empire: showtimes, live seat map, 5 adjacent seats, verified seat-page total (175 for 5), online handling fee seen at checkout (+25) | Verified on real site | ux2–ux4, rehearsal 4 |
| Empire authorized checkout up to the real Al Rajhi payment gateway, login takeover, price guard, "not paid" verification | Tested against real service (no payment made) | rehearsal 4, run 66f4616f4161 |
| Secure in-app takeover (login/payment/OTP in a streamed browser inside the app; no PC window) | Tested offline (full purchase through it); Take control verified on real sites | test_purchase_with_secure_in_app_browser; ux3 |
| Failure classification (dns/network/protocol/timeout/server/denied/human_check) + recovery ladder (Firefox, mobile web, direct retrieval) + learned routes | Tested against real service | ux3/ux4 VOX recovered via mobile/firefox |
| Root-cause diagnosis tool | Run on real sites | acceptance/diag-vox-scene.md |
| VOX showtimes from the public server-rendered movie page (no browser, no model) | Tested offline; page structure verified on real site; **did not run in ux5** (see defects) | public-data-vox.md, ux5 |
| Guided mode for sites that refuse automation (customer taps, Nawa reads the screen and guides, saves confirmation) | Tested offline; homepages load for Scene and VOX on real PC | guided-smoke.md |
| Muvi: Jeddah sessions + seat maps (after removing the forced Accept-Language header) | Tested against real service | ux4 |
| Discounts: chain/bank offers found (meem×Scene BOGO, Riyad×VOX, Al Rajhi), BOGO arithmetic, eligibility caveats | Tested against real service | ux3/ux4 |
| PWA (installable, service worker, notifications), runs persisted and restored after reload/restart | Tested against real service (reload restore) | ux3 |
| Encrypted per-customer browser profiles (isolation, idle sealing with Fernet, 30-day expiry, revoke) | Tested offline | test_customer_profiles_isolated_encrypted_revocable |
| Spend ledger (append-only file, survives DB resets) + budget guards | Tested against real service | ledger/spend.jsonl on founder PC |

## Last acceptance run: ux5 (2026-12-13, run e96bf93b60c3, commit 17f8dc6)
- The ack came at 16 s, the early answer at 26 s, and the final answer at 143 s. Estimated cost 0.76 SAR.
- **Empire:** 8:45 PM 2D, seats D7–D11 verified live, total 175 (tax and fees included on the seat page). Showtimes
  were 6:00, 7:30 (Premiere, rows of 4), 8:45, 9:15 and 10:45 PM.
- **VOX:** showtimes for Jeddah Park and Red Sea Mall after 6 PM. There are no seats or prices, because seat pages
  are refused.
- **Muvi:** no block of 5 seats together.
- **Scene:** no data; the answer offered "Book on Scene Cinemas together".
- **Offers:** Al Rajhi, Riyad and meem×Scene BOGO (caps unconfirmed).
- The VOX booking page `/booking/<id>` gave no response to a plain request within 30 s (public-data-vox-booking.md),
  so there is no public seat or price data for VOX.

## Known defects
- **VOX adapter didn't run in ux5:** `_adapter_first` only runs when the learned route is `guided`. The founder's
  store had learned `mobile` for ksa.voxcinemas.com in ux4, so VOX went through the browser path (108 s). Fix: run
  the adapter whenever it applies, whatever the learned route. For the same reason, no "Book on VOX together" button
  appeared.
- **Profile migration on Windows:** the legacy single-profile check looks for `profile/Default`, which matches
  `profile/default` case-insensitively on Windows, so the migration is skipped and old sign-ins are not carried
  over. A tested fix (detect the legacy profile by its top-level "Local State" file; 27/27 offline tests pass) exists
  as **local commit 271a7d1 on the founder's PC, not pushed**: code pushes from that PC need the founder's yes. On the
  founder's PC the migration was already done by hand.
- **Scene**: Cloudflare refuses automated browsers and every non-browser request (403). Nawa respects this, so it
  has no autonomous Scene data. Only guided mode is available, and no guided booking has been carried out yet.
- **VOX**: Akamai refuses automated browsers after the first page, so seat maps, prices and checkout cannot be
  automated. Showtimes come from the public page. The public page lists early-morning times (4:00am…); verify them
  against the booking page before relying on them.
- Empire run cost and time: about 21 model steps (≈0.33 SAR) per request; there is no deterministic Empire workflow
  yet. The date tile sometimes doesn't switch (ux1).
- The early answer can quote 30-minute-old cached showtimes that later differ (labelled as cached, but confusing).
- Web search is the largest cost item (≈9.8 SAR cumulative). Near-duplicate reuse was added in 4e50ac8; its effect
  has not been measured yet.
- Conversation context (CONVERSATIONS) is in memory. Runs persist to data/runs, but the planner history does not
  survive a restart.
- No user authentication: the customer id is a random id in the browser's localStorage. A hosted deployment needs
  accounts before it is exposed.
- Remote/guided streams have no access control beyond the unguessable run/guided id, which is fine for localhost
  only.
- No hosting yet: it runs on the founder's PC. A data-centre IP may be refused more often by the chains (untested).

## Remaining development tasks (priority order)
1. **Milestone A: first real Empire purchase.** The founder picks a show, authorizes it and pays in the secure
   takeover. Then verify the booking and retrieve the tickets.
2. VOX: guided booking end-to-end with the founder's taps (seat map, price, checkout, tickets). Check whether
   `/booking/<id>` serves seat data to plain requests (in progress in ux5).
3. Scene: guided booking end-to-end. The only fully autonomous route is partner/API access, which needs outreach,
   and that is currently excluded.
4. Deterministic Empire workflow (adapter, like VOX) to cut time and cost; Grand Cinemas coverage.
5. Hosting decision (Saudi-region server vs the founder's PC), user accounts, auth on streams, and secret management
   (NAWA_PROFILE_KEY).
6. Channels: WhatsApp (Meta Business account needed), SMS, iMessage; voice.
7. Other Saudi cities.

## Expenditure (estimated, at list prices, 3.75 SAR/USD)
- This implementation (experiment 001): **≈ 30.30 SAR of the 50 SAR allocation** after run ux5 (2026-12-13), according
  to the Nawa ledger on the founder's PC (spend.jsonl + DB, reconciled). About 19.70 SAR of the allocation remains.
- Largest items: Haiku web_search ≈ 9.8 SAR, Haiku worker steps ≈ 6.5 SAR, the rest planner/synthesis/escalation.
- These are estimates, not provider-confirmed charges. Check the Anthropic Console for actual billing.
- Outstanding financial commitments: **none**. No subscriptions, no auto-recharge, no hosting contract, and no cloud
  browser service. The shared SAR 300 ceiling also covers the other implementation, whose spend is not visible here.

# Status: milestone 1 (browser intelligence)

Labels: Implemented · Tested offline · Tested against a real service · Independently verified · Failed · Blocked ·
Not yet implemented. Code existing ≠ capability working.

## Capabilities

| Capability | Status |
|---|---|
| Chat UI: EN/AR, RTL auto, mobile layout, live worker previews, findings stream, cards, copy/share, stop | Tested offline (synthetic run, desktop + 390px mobile screenshots) |
| Planner: language, relative dates (deterministic calendar), assumptions, task split, memory extraction | Implemented; date calendar tested offline; model behaviour **not yet tested against real model** |
| Browser worker: snapshot (incl. script-clickable divs/SVG, states, frames, tabs), click/type/select/scroll/keys/back/tabs, loading waits | Tested offline (synthetic dynamic site: cookie banner, async showtimes, seat map with sold seats) |
| Seat-map reader (rows, legend mapping, adjacent blocks) | Tested offline + on live Empire page DOM (manual JS run); not yet in an end-to-end run |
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

### Cinema run 1: 2026-12-12, commit 95a2404. **Failed** acceptance (honest result, no fabrication)
* Planner: date resolved correctly (Thu 2026-12-17, ≥18:00), 4 tasks (VOX, Muvi, other cinemas, bank offers).
* VOX: **blocked**. Every load returned `net::ERR_HTTP2_PROTOCOL_ERROR` (headless Chromium rejected).
* Muvi: partial. Reached the Jeddah branch list, but ran out of steps before showtimes (slow site, repeated clicks).
* Other cinemas: guessed non-existent domains. Browser web search returned unusable Bing redirect links.
* Offers: 2 verified Muvi cashback offers (25% web/app; 25% with Tabby/Tamara, min SAR 40, valid to 2026-12-31).
* Final answer correctly said no showtimes/seats were verified and explained why. 131 s, **0.82 SAR** est.
  (61% spent on Sonnet escalations triggered by network errors).

### Cinema runs 2 (Docker) and 3 (native Windows, Google Chrome): 2026-12-12, commit 650ac1b. **Partial**
* Run 2 (Docker, headed Chromium on Xvfb): VOX still **blocked** (HTTP2 error on every page); Muvi city picker failed;
  Cinépolis Cloudflare denial respected; 3 bank offers verified on bank sites. 211 s, 1.63 SAR.
* Run 3 (native, founder's Chrome): **first real showtimes**. VOX Red Sea Mall (Gold 18:45, 19:15, 22:00, 22:30;
  Standard 19:10, 22:30, 23:00), VOX Jeddah Park Premier (18:30–23:30), Empire Al Andalus Mall (18:00, 21:15) with
  seat map reached (35 per seat, currency unconfirmed). VOX booking path blocked even natively. Muvi concluded "no
  Jeddah screenings", which is unreliable because the city picker never switched. 172 s, 1.39 SAR.
* Adjacent seats and a 3-ticket total: **not verified** in any run.

### Cinema runs 4–5 (native Chrome): 2026-12-12, commit 4835c93. **Partial, regression in run 5**
* Run 4 (253 s, 0.72 SAR): VOX Red Sea Mall and Jeddah Park evening showtimes verified (by the "other cinemas"
  worker); 4 bank offers (Al Rajhi×Muvi, Riyad×VOX, BSF×VOX BOGO; SNB correctly rejected as expired).
* Run 5 (259 s, 0.86 SAR), same request: a worker **retracted** VOX showtimes it had read on VOX's page, influenced by
  stored "unreachable / not verified" lessons, and synthesis downgraded them. Knowledge reuse gave no speed/cost gain.
  Lessons grew 9 → 31, mostly near-duplicates, one misspelled domain. Workers drifted onto other workers' sites.
* Muvi city never switched to Jeddah (Hayat Mall wrongly labelled Jeddah). Empire date/city pickers unstable.
* Adjacent seats / 3-ticket total: still **not verified**.

### Padel run 7 and cinema run 6 (native Chrome): 2026-12-12, commit b09a580
* **Padel: passed the core of the secondary scenario.** 110 s, 0.40 SAR. It found Playtomic by itself, plus Prime Padel
  and P1 Padel. Verified Thu 17 Dec slots in 19:00–21:00 with prices:
  * Prime Padel (Al Mohammadiyyah, indoor): 19:00/19:30/20:00, 90 min, SAR 320 per court
  * Padel in Jeddah Park (via Playtomic): 19:30 on 8 courts, Central Court SAR 380
  * P1 Padel: 19:30/21:00, SAR 360
  It ranked them and offered authorized booking. Not covered: Malaeb and other clubs; checkout fees unverified.
* Cinema run 6: 232 s, 0.46 SAR (cheapest cinema run). Empire Al Andalus Thu 17 Dec: 2D 18:00 and 21:15, Premiere
  19:30 and 22:45. No retractions, workers stayed in scope, skipped actions fell 22 → 10. VOX blocked; Muvi shows no
  Thursday sessions (possibly not yet scheduled). Seats/total still not verified (Empire city picker loop ate the steps).

### Cinema run 8 and chalet run 9 (native Chrome): 2026-12-12, commit dc784e5
* Cinema run 8 (203 s, 0.77 SAR): Empire Al Andalus seat map reached again (Thu 17 Dec, 18:00 2D, Screen 5, "35" per
  seat, currency/fees unconfirmed). Adjacent seats still **not verified** (seat colours). New offer: Al Rajhi × VOX
  BOGO (Black/Infinite/Signature). Offered to proceed to seat selection on authorization.
* **Chalet run 9 (251 s, 0.99 SAR): partial.** Dates not given, so it assumed Fri 18 to Sun 20 Dec and said so. It found
  Booking.com, Gathern and Airbnb by itself. Real bookable options for 5 adults + 3 children: Rabie Al Shafa Holiday
  Homes (3BR, ≈ SAR 1,668 total, 9.6/10), Villa 109 Al Shafa (SAR 2,298 incl. tax), and two Airbnb listings
  (SR 1,035 and SR 1,600 incl. fees). Courtyard and mountain view were **not confirmed**, there were no photos, the
  Airbnb links were duplicated, and the Gathern filters failed.

### Chalet run 10 and cinema run 11 (native Chrome): 2026-12-12, commit 729cdaa
* Chalet (192 s, **0.32 SAR**, down from 0.99): private courtyard confirmed (Airbnb L6R-PCE, SR 1,035 / 2 nights,
  up to 10 guests); mountain view confirmed (Beit Al Ward, Booking.com, ≈ SAR 2,699); no property has both, and the
  answer said so with a sensible trade-off. Gathern fixed via a direct search URL (Ash Shifa chalet, SAR 4,340 + SAR
  200 deposit). Links distinct and correct. Photos: only 1 of 4.
* Cinema (211 s, 0.54 SAR): regression. The Empire worker stopped at a header/tile date conflict before the seat map.
  The Muvi worker hit the step limit and lost its summary. The click-loop refusal fired, and no transient VOX lessons
  remain.

### Cinema run 22: commit 1b9d7ef. **Passed (cheapest run: 184 s, 0.40 SAR)**
Empire Al Andalus, Thu 17 Dec 8:45 PM 2D: D2–D4 were selected and verified (the DOM fallback was used because
`div.fixed.inset-0` covered the seats). The total was 105.00 with fees included. The seats were released in one round.
The automatic seats_total finding was recorded, and the answer states it as verified. The Empire worker took 3 steps
and cost 0.013 SAR. Minor issues: the answer printed "SAR" although the page shows no currency, and other sessions in
the time window were not listed. Both are addressed in the prompts after run 22.

### Cinema run 21: commit 4fa7ace. **Passed: 3 adjacent seats + total verified live, seats released**
Empire Al Andalus Mall, Thu 17 Dec. 6:00 PM: E8–E10. The seats were covered by a leftover dialog layer
(`div#radix-…`), so the DOM-click fallback was used. 8:45 PM: D2–D4, with no overlay. In both checks the seats were
selected and verified on the map. The page showed "Ticket 3 X 35.00 (PRIME)", "Sub Total 105.00", "Incl. Tax & Fees
27.39" and "Grand Total 105.00". The seats were released in one round, and the total went back to 0.00. The answer
recommended D2–D4 at 8:45 PM, 105.00 with fees included, and noted that no currency is printed. No Empire bank offer
was found. The verified BOGO offers (Al Rajhi, BSF, Riyad Bank) apply at VOX, which stayed blocked. Muvi had no
Jeddah sessions. No purchase was made. 220 s, 0.89 SAR. **Defect:** the answer called the 6:00 PM seats unverified
because it followed the worker's summary. Fixed: a verified check now records a machine-verified finding, which the
synthesizer must keep.

### Cinema run 20: commit 37c4425. **Failed: seat clicks never registered**
Empire Al Andalus, Thu 17 Dec 6:00 PM. check_seats_total closed the PG15 modal, then three rounds of real clicks on
E8–E10 selected nothing (total stayed 0.00); the worker's own click_xy attempts and a Sonnet escalation also failed.
Nawa reported honestly that no seats or total were confirmed. No purchase offer was made. 181 s, 0.78 SAR.
**Fix:** the check hit-tests each seat centre, reports what covers it, tries Escape, and falls back to dispatching
the click on the seat element (by label). fees_included is only reported after a verified selection.

### Cinema run 19: commit ce0c591. **Seats + total verified first try; fees reported as included; E8 not released**
Same result as run 18: E8–E10, 3 × 35.00 = 105.00 grand total with fees included (fees_included=true), no retries
needed. E8 still showed as selected after 4 release rounds. Cause (reproduced offline): E8 was the last seat clicked,
the cursor stayed over it, and its hover colour matches "selected", so each round clicked it again. **Fix:** the
pointer is parked off the map after each click and before each read. Release also compares the price summary with
its pre-selection state and logs each round. 204 s, 0.60 SAR.

### Cinema run 18: commit 8f71e5a. **Seats + total verified by the deterministic check; release incomplete**
Empire Al Andalus Mall, Thu 17 Dec 6:00 PM 2D: `check_seats_total` selected E8–E10 (verified by re-reading the map)
and read "Ticket 3 X 35.00 (PRIME)", Sub Total 105.00, "Incl. Tax & Fees 27.39", Grand Total 105.00. Its first call
lost the clicks made right after the rating modal closed (nothing selected, honestly reported). After the second
call, E8 stayed selected. VOX was blocked (HTTP2), and Muvi shows the film as advance booking with no Jeddah times.
Verified BOGO bank offers apply to VOX (Riyad Bank, Al Rajhi, BSF) and Muvi (Al Rajhi), not Empire. 285 s,
1.05 SAR. No purchase, and authorize was never called. **Fix:** retry only the missing seats, release until clear,
and report the fees as included in the total.

### Cinema runs 16–17: commit d62c0c1. **Partial: seat map reached fast, total not read**
The stored deep links worked. The Empire worker reached the seat map about 20 s into each run and found adjacent
blocks E8–E10 both times. A PG15 age-rating modal covered the seat map, and closing it shifted the element ids. The
worker did not read the 3-ticket total and did not release the seats. Costs 0.55 and 0.80 SAR. **Fix (commit
c10b2aa):** a deterministic `check_seats_total` tool closes blocking overlays, clicks the chosen seats by
coordinates, re-reads the map to confirm they are selected, reads the price summary, then clicks them again and
confirms nothing stays selected. Tested offline on the synthetic cinema (overlay, toggle, total, release).

### Cinema run 15: commit d5e8b7f
Not reached: the planner merged Empire into a generic "other cinemas" task, and that worker found Empire's city
selector stuck on Jazan and gave up. The planner's choice of tasks varied between runs. 235 s, 0.82 SAR. **Fix:**
productive deep links (URLs where verified facts were found) are stored per domain as navigation knowledge, shown to
the planner, and offered to workers on that domain. Known productive providers each get their own task, started at
their productive URL.

### Cinema run 14: commit a3822e8. **Primary scenario reached: 3 adjacent seats + total verified**
* Date resolved deterministically: Thu 2026-12-17.
* read_seat_map on Empire Al Andalus (18:00, 2D, Screen 5) returned the full map (A/B/C Standard mostly free, D/E/F
  Prime partly taken, G Premium sold out) and recommended Prime E8–E10.
* Seats selected to read the total: 3 × 35.00 = **105.00 grand total** ("Incl. Tax & Fees 27.39" shown; currency not
  printed, SAR implied). No checkout, payment or login. The final answer offered authorized purchase.
* Defects: selection wasn't re-verified after messy clicks (one click may have hit D8), and the seats weren't
  released (hold ended when the browser closed). 206 s, 0.77 SAR. Fix: the seat map returns a `selected` list,
  re-read after selecting, explicit release + verification, and fees-inclusion stated.

### Cinema run 13: commit 62b0cc0
The planner resolved "next Thursday" as 24 Dec (runs 1–12: 17 Dec). The model's date interpretation was
inconsistent. The film isn't listed in Jeddah on 24 Dec, so no seat map was reached. 218 s, 0.70 SAR. **Fix:**
weekday/tomorrow/tonight/weekend references (EN + Saudi Arabic) are now resolved deterministically in code and
handed to the planner as fixed facts (convention: first such weekday after today, stated to the customer).

### Cinema run 12 (native Chrome): commit 261ed19
read_seat_map was called and its legend was mapped correctly, but the worker never acted on the blocks. **Root
cause:** data-tool results reached the model cut to 600 characters, so the blocks never arrived, and the worker
judged the colours "ambiguous". Also: a Windows cp1252 crash reading seatmap.js, and select_option failing on
custom dropdowns. Empire's full Thursday listing was verified (2D 18:00/20:45/21:15, Premiere 19:30/22:45, Sphera
20:30, 4DX 19:45/23:00). 210 s, 0.54 SAR.

Fixes: full data-tool results (seat map, find_text, search, images) are passed to the next prompt; read_seat_map
retries until the grid renders, returns a deterministic recommended block, and is declared authoritative; tool
outputs are logged into diagnostics; UTF-8 file reads; custom-dropdown support in select_option.

Seat maps (after studying Empire's real seat page): new deterministic `read_seat_map` tool. It detects the seat
grid generically (dominant size cluster of small cells), reads row letters and zone headings, maps each seat's
colour signature to the page legend (EN/AR keywords, nearest colour), drops spacer cells, and lists blocks of N
adjacent available seats split at aisles. On the live Empire seat page it reproduced the map exactly (Occupied
grey and House Seat green vs Available outline). The worker may select the chosen seats only to read the total, then
must release them. It never proceeds to payment.

Fixes after runs 10–11: final wrap-up turn when the step limit is reached (records + honest summary + lessons);
conflicting date indicators handled instead of stopping; get_images also returns og:image and background images.

Fixes after runs 8–9: transient-lesson filter fixed (HTTP2/ERR_ codes previously slipped through the word boundary);
same control clicked more than 4 times is refused with alternatives; `get_images` tool and photo capture for
properties/venues; requirements checked in amenities/description/photos; direct search-URL fallback for broken
filters; escalation window 3 steps.

Fixes after run 6–7: more transient patterns purged (HTTP2/ERR_/fallback/"no sessions"), lessons for never-loaded
domains purged, stricter de-dup (overlap ≥ 60%) and max 8 lessons per domain, startup de-dup; productive workers get
up to 15 extra steps; repeated-click detector suggests URL/search/keyboard alternatives; placeholder URLs replaced.

Fixes after runs 4–5: findings read on a provider page can't be retracted (only a `correction` finding with evidence
overrides; synthesis told the same); lessons are procedural only (transient blocked/unreachable/unverified lessons
rejected and purged), de-duplicated, max 6 supplied, saved only for domains actually loaded, validated only by
findings on that domain; workers see sibling tasks and are told to stay in scope; verify branch city; record listing
data before opening booking links; persistent 7-day search cache, max 3 searches per worker.

Fixes after runs 2–3: `tzdata` (Windows crash before any event), crashes always emit failed+done; hidden
radio/checkbox inputs exposed through their labels with radio/checked state (Muvi city picker root cause: selecting a
city changed no text, so the worker saw "no visible change" and never pressed Select); click verification now counts
checked/disabled/expanded state; colour state on text-less elements (seat maps vs legend); up to 3 same-page actions
per turn; strict tool schemas plus markup sanitising (fixes garbled evidence); per-run search cache, max 4 searches
per worker, 1 search per call; max 2 escalations per worker.

Fixes after run 1: headed Chromium on a virtual display in Docker (no headless variant); provider web-search tool for
discovery (browser search as fallback); no escalation on network failures; unreachable/non-existent domain detection
with "don't retry" guidance; deterministic waiting for spinners; "no visible change" click verification; warnings on
repeated wait/look; lessons tagged with their domain (no more `chromewebdata`); worker actions logged to stdout.

## Cost records

| Date | What | Estimated SAR |
|---|---|---|
| 2026-12-12 | Development (no paid API calls) | 0.00 |
| 2026-12-12 | Cinema run 1 (Haiku 66 calls 0.18, Sonnet escalation 14 calls 0.50, planner+synthesis 0.14) | 0.82 |
| 2026-12-12 | Cinema run 2 (Docker), web search was the largest item | 1.63 |
| 2026-12-12 | Cinema run 3 (native Chrome) | 1.39 |
| 2026-12-12 | Cinema runs 4–5 (native Chrome) | 1.58 |
| 2026-12-12 | Cinema run 6 + padel run 7 | 0.86 |
| 2026-12-12 | Cinema run 8 + chalet run 9 | 1.76 |
| 2026-12-12 | Chalet run 10 + cinema run 11 | 0.86 |
| 2026-12-12 | Cinema run 12 | 0.54 |
| 2026-12-12 | Cinema run 13 | 0.70 |
| 2026-12-12 | Cinema run 14 | 0.77 |
| 2026-12-12 | Cinema run 15 | 0.82 |
| 2026-12-12 | Cinema runs 16–17 | 1.35 |
| 2026-12-12 | Cinema run 18 | 1.05 |
| 2026-12-12 | Cinema run 19 | 0.60 |
| 2026-12-12 | Cinema run 20 | 0.78 |
| 2026-12-12 | Cinema run 21 | 0.89 |
| 2026-12-12 | Cinema run 22 | 0.40 |
| | **Total estimated to date** | **≈ 16.8** |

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
