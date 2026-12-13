# Guided mode smoke test: Scene + VOX (2026-12-13)

Build: milestone-1 @ 459f9c4. Server run natively (`run-native.ps1`, `NAWA_BROWSER_CHANNEL=chrome`), seed marks
`scenecinemas.sa` and `ksa.voxcinemas.com` as `route=guided`.

Method: PowerShell only, no chat. For each site: `POST /api/guided/start`, wait 10 s, capture the guided Chrome window
(PrintWindow on the Chrome process started with `guided-profile`), `POST /api/guided/{id}/guide` once, then
`POST /api/guided/{id}/close`. **Nothing was clicked, typed or scrolled inside either site**; the run only watched.

Goal sent: "Find five tickets for Avengers: Doomsday in Jeddah on Saturday after 6 PM, five adjacent seats, best price".

| Site | start | Homepage in guided Chrome after 10 s | guide latency | close |
|---|---|---|---|---|
| Scene `https://www.scenecinemas.sa/` | 200, 3 s | **Loaded**: real "Movies at Scene" page, nav (See A Movie / Our Cinemas / Food & Drinks / Offers), no Cloudflare challenge | 5 s | 200 |
| VOX `https://ksa.voxcinemas.com/` | 200, 3 s | **Loaded**: real homepage, nav + cinema/movie selectors, no Akamai denial (hero banner still loading at 10 s) | 5 s | 200 |

Screenshots: `guided-smoke-scene.png`, `guided-smoke-vox.png` (window capture; the right edge is clipped by display scaling).

## Guide replies (Nawa reading the screen)

Scene (`822dab542e98`):
```json
{"say":"أهلاً! الموقع يسألك تختار اللغة أول شي. اضغط على العربية عشان نكمل بسهولة، وبعدين نختار فلم Avengers: Doomsday في جدة يوم السبت بعد المغرب.",
 "facts":["Language selection popup is showing: English and العربية","Site is Scene Cinemas homepage, currently on Movies at Scene page","Goal: 5 adjacent seats for Avengers: Doomsday in Jeddah, Saturday after 6 PM, best price"],
 "stage":"browsing"}
```

VOX (`d3b5e6900828`):
```json
{"say":"أهلاً! اضغط أول على زر Accept All Cookies عشان تقفل الرسالة، بعدين اختار السينما من Select Your Cinema(s) وحط جدة.",
 "facts":["VOX Cinemas homepage loaded","Cookie consent banner visible at bottom","Cinema selector and movie selector visible at top","Avengers: Doomsday featured in banner, 'Book Tickets' button visible"],
 "stage":"browsing"}
```

(An earlier Scene attempt, `d863ab097734`, also loaded and guided fine, but its full-screen capture showed the Claude app
in front of Chrome, so it was discarded and rerun with a window capture.)

## Server errors

None: every guided call returned 200. One warning on close:
`nawa/guided.py:145: RuntimeWarning: coroutine 'Connection.close' was never awaited`. `/api/guided/{id}/close` is a
sync handler, so `asyncio.ensure_future(self.ws.close())` runs with no event loop and the CDP websocket is never closed
cleanly. Harmless here (Chrome is terminated and no guided Chrome processes were left), but the handler should be
`async def` (or await the close).

## Observations for the guide prompt

- Both replies say "tap Arabic" / "Accept All Cookies" first. The cookie advice should prefer the privacy option
  (reject non-essential) where the site offers one.
- Scene's language popup was seen by the guide (~12 s) but not yet in the 10 s capture, so the guidance matched the screen.
