# VOX public-data check — 2026-12-13

Request identity: `NawaDiag/1.0 (personal assistant; public data check)`, plain GET, no cookies sent or stored, no browser.
robots.txt allows the movie page, `/booking/<id>` and `/api/carousel` for this UA.

## 1. tools/discover_public_data.py
- Movie page `/movies/avengers-doomsday?d=20261219`: **200 text/html, ~169 KB** (Akamai script `/akam/13/...` present but no challenge).
- 15 own script bundles fetched (all 200). Only data endpoint referenced: `/api/carousel` (marketing carousel, not tried — no showtime/seat keyword).
- **No JSON endpoint with session/seat/price keys** → no endpoint re-fetches done.

## 2. curl.exe on the plain URL
- `curl.exe` with the same UA **hung with no response for >5 min** and was stopped (likely Akamai TLS-fingerprint tarpit for curl). Not a 403/429.
- The same URL fetched once more with Python urllib (same UA): **200**, 169,121 bytes.

## 3. Showtimes ARE in the server-rendered HTML
No "PM"/`data-session`; times are lowercase `am/pm` inside `<a class="action showtime" href=".../booking/<cinema>-<session>" data-id=...>`,
grouped by `<h3 class="highlight">Cinema - City</h3>` and `<strong>Format</strong>`. 205 unique booking links, 14 cinemas, date strip Thu 17 – Thu 24 Dec.

Excerpt (structure):
```html
<h3 class="highlight">Al Qasr Mall - Riyadh</h3>

<ol class="showtimes">
<li>
<strong>Standard</strong>
<ol>
<li data-id="0041-296665">
<a class="action showtime" href="https://ksa.voxcinemas.com/booking/0041-296665" data-id="0041-296665">4:00am </a>
</li>
```

### Jeddah, Sat 19 Dec 2026 (as served)
- **Jeddah Park - Jeddah / Premier** (24 sessions): 4:00am, 4:30am, 5:00am, 7:30am, 8:30am, 9:00am, 10:30am, 11:30am, 12:00pm, 1:30pm, 2:30pm, 3:00pm, 4:30pm, 5:30pm, 6:00pm, 7:30pm, 8:30pm, 9:00pm, 10:30pm, 11:30pm, 12:00am, 1:30am, 2:30am, 3:00am
- **Red Sea Mall - Jeddah / GOLD** (16 sessions): 4:40am, 5:35am, 8:15am, 9:00am, 11:30am, 12:10pm, 2:40pm, 3:15pm, 5:45pm, 6:20pm, 8:50pm, 9:25pm, 11:50pm, 12:30am, 2:50am, 3:59am
- **Red Sea Mall - Jeddah / Standard** (14 sessions): 6:00am, 6:30am, 9:15am, 9:45am, 12:30pm, 1:00pm, 3:45pm, 4:15pm, 7:00pm, 7:30pm, 10:10pm, 10:40pm, 1:15am, 1:45am

All cinemas listed for 19 Dec: Al Qasr Mall - Riyadh; Atyaf Mall - Riyadh; Century Corner - Riyadh; Hail Square - Hail; Jeddah Park - Jeddah; Jubail Galleria Mall - Jubail; Red Sea Mall - Jeddah; Roshn Front - Riyadh; Sahara Mall - Riyadh; Tabuk Park - Tabuk; The Esplanade; The Roof - Riyadh; The Spot, Sheikh Jaber - Riyadh; Via Riyadh

Note: the earliest times (4:00am–7:30am) look unusual for KSA; they may be past-midnight shows of the business day or a timezone quirk in the page — verify against the booking page before relying on them.

## 4. Seats / prices
- **Not present** in the movie page: no seat layout, availability, price or SAR amounts.
- They would live behind `/booking/<cinema>-<session>` (robots-allowed), which was **not fetched** in this check (outside the brief).

## Scene
`https://www.scenecinemas.sa/` → **HTTP 403** to the plain honest request; run stopped there (see public-data-scene.json).
