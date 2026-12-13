# VOX + Scene: root-cause diagnosis (2026-12-13, founder PC, milestone-1 @ 6987346)

Raw data: `diag-vox-scene.json` (tools/diagnose.py). Screenshots: `diag-normal-chrome-*.png`.
Read-only page loads only. No logins, no forms, no stealth or evasion settings, no settings changed on the PC.

## Network facts for this PC (read only)

| Check | Result |
|---|---|
| WinHTTP proxy | Direct access (no proxy server) |
| WinINET (Internet Settings) | ProxyEnable=0, no ProxyServer, no PAC URL |
| Antivirus (SecurityCenter2) | Windows Defender only |
| HTTPS interception | None. Cert issuers are the real ones (VOX: DigiCert, Scene: Google Trust Services). |
| VPN | No VPN adapter. Only Wi-Fi + a WSL Hyper-V adapter are up. Cloudflare trace: `warp=off gateway=off loc=SA` |
| Uplink | Saudi mobile/ISP IPv6 (2001:16a2::/32). Same results over IPv4 and IPv6 (`curl -4` / `curl -6`). |
| curl h2 | Not testable with curl: Windows curl 8.23 and Git curl 8.14 are built without HTTP/2. I used Python httpx[http2] instead (installed to a scratch folder, not the venv). |

## Per-site table

✓ = site content loads, ✗ = fails. A slash separates the first page load from a second page load in the same browser.

| Layer / route | VOX `ksa.voxcinemas.com` (Akamai) | Scene `www.scenecinemas.sa` (Cloudflare) |
|---|---|---|
| DNS | ✓ CNAME edgekey.net → akamaiedge, A + AAAA | ✓ CNAME cdn.cloudflare.net, A + AAAA |
| TCP + TLS 1.3, ALPN | ✓ h2 (DigiCert) | ✓ h2 (Google Trust Services) |
| HTTP/1.1, honest UA (Python) | ✓ 200 (booking → 302 to login/guest) | ✗ **403** "Sorry, you have been blocked" |
| HTTP/1.1, Chrome UA on a non-Chrome TLS stack | ✗ read timeout (tarpit) | ✗ 403 |
| h2 (httpx), curl UA / Chrome UA | ✓ 200 / ✓ 200, `_abck` `bm_sz` `ak_bmsc` = Akamai Bot Manager | ✗ 403 / ✗ 403, cf-ray, `__cf_bm` |
| curl h1 (Schannel) | ✓ 200 home + movie, 302 booking | ✗ 403 on HTML pages. ✓ 200 on robots.txt and favicon. |
| Playwright Chromium headless | ✗ `ERR_HTTP2_PROTOCOL_ERROR` | ✗ 403 "Attention Required" |
| Playwright Chrome headless | ✗ `ERR_HTTP2_PROTOCOL_ERROR` | ✗ 403 |
| Playwright Chrome headed, first page | ✓ 200 home, movie, booking | ✓ 200 home |
| Playwright Chrome headed mobile (Pixel 7), first page | ✓ 200 | ✓ 200 |
| Playwright Firefox headed, first page | ✓ 200 | ✓ 200 |
| Playwright WebKit headless | ✓ 200 | ✗ 403 "Just a moment..." (challenge) |
| **Nawa's exact profile** (persistent context, Chrome, ar-SA, geolocation), fresh profile, headless | ✗ / ✗ HTTP2 reset | ✗ 403 / ✗ 403 |
| **Nawa's exact profile**, fresh profile, headed | ✓ home / ✗ **movie page HTTP2 reset** | ✓ home / ✗ **movie page 403** |
| **Normal Chrome, no automation**, fresh profile, one URL per window | ✓ home, movie, booking | ✓ home (language picker) |
| **Normal Chrome, no automation**, same profile, several pages in a row | ✓ home → movie → booking (`/booking/…/guest`, login-or-guest page) | ✓ home → `/movies/avengers-doomsday` with **showtimes listed** (Scene Ajdan Walk …) |

## Verdicts

- **VOX:** not DNS, not network, not TLS, not a proxy or antivirus, and not a VOX outage. Akamai Bot Manager lets the first request from a real browser through. Once its sensor script has run in the page, it resets the HTTP/2 stream for browsers it classifies as automated. Headless browsers are refused on the very first request. A normal Chrome on the same PC and IP browses home → film → booking without trouble.
- **Scene:** not DNS, not network, not TLS, not a proxy or antivirus. The site is not down for this IP either: a normal Chrome on the same IP gets in and sees showtimes. A Cloudflare WAF / bot-management rule returns 403 "Sorry, you have been blocked" to non-browser clients and to headless browsers on the first request. Automated headed Chrome passes the first page and is blocked from the second. Static files (robots.txt, favicon) are never blocked.

## Root cause

For both sites the failure is the merchant's **bot-management access control reacting to an automation-controlled browser**. It is not a technical incompatibility. The evidence:

1. Every lower layer is clean: DNS, TCP, TLS 1.3 with h2, no proxy, no VPN, no HTTPS interception.
2. The same PC, IP and Chrome binary succeed across several pages when Chrome is **not** driven by automation.
3. The same Chrome driven by Playwright with Nawa's exact settings passes page 1 and is refused on page 2. The refusal follows the automation, not the network or the URL.
4. Headless is refused at once on both sites (the classic first-request signal).

The earlier "Scene 403" and "VOX HTTP2_PROTOCOL_ERROR" in the Nawa runs are this same control. They are not Nawa bugs or network faults. Nawa's ar-SA / persistent-profile settings are not the cause: a fresh profile behaves the same way.

This is an explicit merchant access control aimed at automated clients. Under the founder's directive ("where an explicit access denial exists, investigate supported alternative access routes rather than evading that denial"), I did **not** test stealth patches, webdriver-flag hiding, fingerprint spoofing or CAPTCHA solving. Those would be evasion.

## Remaining viable, legitimate routes (not yet tested; for the founder to choose)

1. **Customer-in-the-loop takeover in a normal, non-automated browser.** Nawa-managed cloud VM or browser, streamed to the PWA. The customer drives the protected steps themselves (seat map, checkout). Nawa reads the screen and guides them. The evidence shows a non-automated Chrome is admitted. Needs a decision on what Nawa may do in that browser.
2. **Supported booking channels:** the official VOX app (Majid Al Futtaim) and the Scene app, if they expose a guest or deep-link booking flow the customer completes. Still to be investigated.
3. **Partner / affiliate or API access** (both chains sell through aggregators). This requires merchant outreach, which is excluded at this stage. Recorded as an option only.
4. Discovery and pricing that do not need the protected pages: VOX home, film and showtime HTML via plain HTTP (200 to an honest UA, so the site serves it to non-browsers today). Scene static/sitemap only. Useful for discovery, not for seat maps or checkout.

## Reusable lesson (operational learning)

When a site fails, compare **automated headed page 2** with **normal Chrome page 2** on the same machine. If normal Chrome passes and automation fails on page 2, the cause is a bot-management control, not the network or the engine. Stop trying engines and alt routes and switch to the customer-takeover or supported-channel path. `tools/diagnose.py` currently tests only one page per route, so it reports this case as "headed OK" for both sites. It should gain a two-page check.
