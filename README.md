# Nawa (نوى): Experiment 001, "Nawa Challenger"

Nawa is a personal assistant for customers in Saudi Arabia. It takes a request in English, Arabic, Saudi dialect or
a mix, investigates real websites, verifies what it sees, recommends options and can book them with the customer's
explicit authorization. The current scope is **cinema only** (Jeddah first: Empire, VOX, Muvi, Scene, Grand).

Read these before changing anything:
- [AGENTS.md](AGENTS.md): architecture, product requirements and hard rules.
- [docs/STATUS.md](docs/STATUS.md): what works, known defects, remaining work and spend.

## Requirements
- Windows 10/11 with PowerShell (the founder's setup), or Linux/macOS for development.
- Python 3.11+ (tested on 3.13). Google Chrome installed, for the native run.
- An Anthropic API key with a spend limit you control.
- Optional: Docker Desktop. VOX refuses automated browsers inside Docker, so the native run is the reference.

## Install and run (Windows, native: the reference setup)
```powershell
git clone https://github.com/alfadul881/Nawa
cd Nawa
git checkout milestone-1
.\run-native.ps1
```
The first run copies `.env.example` to `.env`, opens it in Notepad, then exits. Set `ANTHROPIC_API_KEY`,
`NAWA_BUDGET_SAR` (hard spend ceiling, in SAR) and `NAWA_BROWSER_CHANNEL=chrome`, save the file, then run
`.\run-native.ps1` again. It then:
1. creates `.venv` and installs `requirements.txt`;
2. installs Playwright's Chromium and Firefox (`python -m playwright install chromium firefox`);
3. starts `uvicorn nawa.server:app --port 8000` with a visible browser, and opens http://localhost:8000.

Stop it with Ctrl+C. The browser windows that Nawa opens are part of the run, so leave them open.

## Docker (optional)
```powershell
.\run.ps1          # first run creates .env and opens it; second run builds, starts and opens http://localhost:8000
docker compose down
```
Docker runs headed Chromium on Xvfb. Data, the spend ledger and tickets are kept in volumes or bind mounts
(see docker-compose.yml).

## Development and tests
```bash
python -m venv .venv
. .venv/bin/activate              # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m playwright install chromium firefox
pytest -q tests/test_offline.py   # 27 offline tests; synthetic sites and scripted model, no API spend
uvicorn nawa.server:app --reload --port 8000
```
Offline tests are engineering checks, not real-world acceptance. Real acceptance runs happen on the founder's PC,
and their evidence is in `acceptance/`.

## Diagnostic tools
- `python tools/diagnose.py URL [URL...] --normal-chrome --out acceptance/diag-x.json`: checks each layer in turn
  (DNS, TLS/ALPN, HTTP/1.1, curl h1/h2, each browser engine, headless vs headed, mobile, normal Chrome) and reports
  where the site fails.
- `python tools/discover_public_data.py URL --out f.json`: finds the data a site serves to plain, honest requests,
  and respects robots.txt.

## Using Nawa
- Type a request, for example: "Find five tickets for Avengers: Doomsday in Jeddah on Saturday after 6 PM, five
  adjacent seats, best price. I rather Seen cinema."
- One progress card shows a live preview. **Open browser** shows the live view, with **Stop** and
  **Take control of the browser**.
- The answer comes with tap-to-book buttons. Booking opens an Authorize box (option plus maximum amount). For login,
  card and OTP steps, a **secure browser opens inside the app**: Nawa pauses, the customer types, and Nawa never
  sees the values and never presses Pay. Nawa then verifies the booking and saves the tickets, a calendar file and
  share options.
- For sites that refuse automated browsers (VOX, Scene), the answer offers **Book on … together**: a normal browser
  streamed into the app, where the customer taps and Nawa guides.
- ☰ menu: memory, **Forget all my site logins**, developer details (cost, diagnostics).
- The app can be installed as a PWA from the browser. If it is closed mid-run, the result is there when it reopens.

## Secrets and data
- Secrets live only in `.env`, which is gitignored. Never commit keys, cookies, profiles, tickets or the database.
- Gitignored runtime folders: `data/` (SQLite, runs, profile key), `profile/` (encrypted per-customer browser
  profiles), `tickets/`, `ledger/`, `guided-profile/`.
- The spend ledger `ledger/spend.jsonl` is append-only and survives database resets.
