"""Runtime configuration. Everything is overridable with environment variables (.env supported)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


# USD per million tokens: (input, output). Cache reads bill at 0.1x input, cache writes at 1.25x input.
# Source: Anthropic pricing table as of 2026-11. Costs computed from these are ESTIMATES, not provider-confirmed charges.
PRICES_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-fable-5-2": (8.00, 40.00),
}
USD_TO_SAR = 3.75


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("NAWA_DATA_DIR", "data")))
    # Model routing: cheap model for routine browser steps, stronger models for planning,
    # synthesis and when a worker gets stuck.
    model_worker: str = field(default_factory=lambda: _env("NAWA_MODEL_WORKER", "claude-haiku-5-5"))
    model_escalation: str = field(default_factory=lambda: _env("NAWA_MODEL_ESCALATION", "claude-sonnet-5-5"))
    model_planner: str = field(default_factory=lambda: _env("NAWA_MODEL_PLANNER", "claude-sonnet-5-5"))
    model_synth: str = field(default_factory=lambda: _env("NAWA_MODEL_SYNTH", "claude-sonnet-5-5"))
    # Hard spend ceiling for this experiment (SAR, estimated). 0 = no model calls allowed.
    budget_sar: float = field(default_factory=lambda: float(_env("NAWA_BUDGET_SAR", "0")))
    per_request_budget_sar: float = field(default_factory=lambda: float(_env("NAWA_REQUEST_BUDGET_SAR", "2.0")))
    headless: bool = field(default_factory=lambda: _bool("NAWA_HEADLESS", True))
    chrome_path: str | None = field(default_factory=lambda: os.environ.get("NAWA_CHROME_PATH") or None)
    max_workers: int = field(default_factory=lambda: int(_env("NAWA_MAX_WORKERS", "4")))
    worker_max_steps: int = field(default_factory=lambda: int(_env("NAWA_WORKER_MAX_STEPS", "30")))
    worker_timeout_s: int = field(default_factory=lambda: int(_env("NAWA_WORKER_TIMEOUT_S", "300")))
    timezone: str = field(default_factory=lambda: _env("NAWA_TZ", "Asia/Riyadh"))
    home_city: str = field(default_factory=lambda: _env("NAWA_HOME_CITY", "Jeddah"))
    # Arabic dialect until the customer's memory says otherwise (hijazi, najdi, eastern, southern, msa).
    default_dialect: str = field(default_factory=lambda: _env("NAWA_DIALECT", "hijazi").lower())
    # Early answer: after this many seconds, answer from the sources that already have verified results, and keep
    # checking the rest in the background. A source whose site does not load is dropped at once.
    answer_after_s: int = field(default_factory=lambda: int(_env("NAWA_ANSWER_AFTER_S", "20")))
    # "api" = model provider's web search tool (reliable, ~0.04 SAR/search); "browser" = DuckDuckGo/Bing in the browser (free, flaky)
    search_mode: str = field(default_factory=lambda: _env("NAWA_SEARCH", "api"))
    web_search_tool: str = field(default_factory=lambda: _env("NAWA_WEB_SEARCH_TOOL", "web_search_20250305"))
    model_search: str = field(default_factory=lambda: _env("NAWA_MODEL_SEARCH", "claude-haiku-5-5"))
    # Browser: "chromium" = full Chromium in new headless mode (closer to a normal browser than headless-shell);
    # "chrome" = installed Google Chrome (native Windows runs). Empty = Playwright default.
    browser_channel: str = field(default_factory=lambda: _env("NAWA_BROWSER_CHANNEL", "chromium"))
    llm_provider: str = field(default_factory=lambda: _env("NAWA_LLM_PROVIDER", "anthropic"))
    # Checkout runs in a persistent browser profile so the customer's own site logins survive between purchases.
    # It lives outside data/ so resetting Nawa's database does not log the customer out.
    profile_dir: Path = field(default_factory=lambda: Path(_env("NAWA_PROFILE_DIR", "profile")))
    # Confirmation pages, tickets and downloads from authorized purchases (local only).
    tickets_dir: Path = field(default_factory=lambda: Path(_env("NAWA_TICKETS_DIR", "tickets")))
    # Append-only spend ledger, kept OUTSIDE the database so a database reset never resets financial accounting.
    spend_ledger: Path = field(default_factory=lambda: Path(_env("NAWA_SPEND_LEDGER", "ledger/spend.jsonl")))
    # How long Nawa waits for the customer during a secure takeover (login/payment/OTP).
    takeover_timeout_s: int = field(default_factory=lambda: int(_env("NAWA_TAKEOVER_TIMEOUT_S", "900")))
    # Purchases need a browser window the customer can see and type into (native run, not Docker).
    takeover_visible: bool = field(default_factory=lambda: _bool("NAWA_TAKEOVER_VISIBLE",
                                                                  not _bool("NAWA_HEADLESS", True) and not os.path.exists("/.dockerenv")))

    # Secure takeover inside the Nawa web app (live browser view + the customer's own clicks/typing): no customer-side
    # software, works headless/Docker/cloud. Frames and keystrokes go only between the customer's app and the browser.
    remote_takeover: bool = field(default_factory=lambda: _bool("NAWA_REMOTE_TAKEOVER", True))

    @property
    def can_takeover(self) -> bool:
        return self.takeover_visible or self.remote_takeover


settings = Settings()
for _d in (settings.data_dir, settings.tickets_dir, settings.spend_ledger.parent):
    _d.mkdir(parents=True, exist_ok=True)
