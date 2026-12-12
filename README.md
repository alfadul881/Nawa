# Nawa (نوى): Experiment 001

A personal assistant for Saudi customers that operates real websites on your behalf. Milestone 1 is
**general-purpose browser intelligence**: you type a natural request, and Nawa finds and operates the relevant
sites, verifies what it sees, compares options and offers to proceed. It stops before payment.

## Launch (Windows, Docker Desktop)

```powershell
git clone https://github.com/alfadul881/Nawa; cd Nawa
.\run.ps1          # first run creates .env and opens it in Notepad: set ANTHROPIC_API_KEY and NAWA_BUDGET_SAR
.\run.ps1          # builds, starts and opens http://localhost:8000
```

**Recommended for now: the native run** (`.\run-native.ps1`, Python 3.11+). It uses a visible browser on your PC, and
some sites (VOX) refuse automated browsers inside Docker but load in a normal desktop browser. Set
`NAWA_BROWSER_CHANNEL=chrome` in `.env` to use your installed Google Chrome.
Stop the Docker version with `docker compose down`.

Secrets live only in `.env`, which is gitignored. Never paste keys into chat or commit them.

## Using it

Type requests in English, Arabic, Saudi dialect or a mix. While it works you see each browser worker's live
screenshot, its current action and the facts it has verified. Results come back as cards marked verified or
unverified, with Copy, Share, Open and **Book this…**. Booking needs an explicit authorization dialog, and Nawa then
prepares the booking only up to the payment step. The ☰ panel shows memory (view, add, delete, on/off), estimated
cost against your budget, learned sites and per-run diagnostics.

## Development

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
playwright install chromium
pytest            # offline engineering tests (synthetic site + scripted model; not real-world evidence)
uvicorn nawa.server:app --reload
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/STATUS.md](docs/STATUS.md) (capabilities, evidence,
costs, defects, next steps).
