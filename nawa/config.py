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
    max_workers: int = field(default_factory=lambda: int(_env("NAWA_MAX_WORKERS", "3")))
    worker_max_steps: int = field(default_factory=lambda: int(_env("NAWA_WORKER_MAX_STEPS", "30")))
    worker_timeout_s: int = field(default_factory=lambda: int(_env("NAWA_WORKER_TIMEOUT_S", "300")))
    timezone: str = field(default_factory=lambda: _env("NAWA_TZ", "Asia/Riyadh"))
    home_city: str = field(default_factory=lambda: _env("NAWA_HOME_CITY", "Jeddah"))
    # "api" = model provider's web search tool (reliable, ~0.04 SAR/search); "browser" = DuckDuckGo/Bing in the browser (free, flaky)
    search_mode: str = field(default_factory=lambda: _env("NAWA_SEARCH", "api"))
    web_search_tool: str = field(default_factory=lambda: _env("NAWA_WEB_SEARCH_TOOL", "web_search_20250305"))
    model_search: str = field(default_factory=lambda: _env("NAWA_MODEL_SEARCH", "claude-haiku-5-5"))
    # Browser: "chromium" = full Chromium in new headless mode (closer to a normal browser than headless-shell);
    # "chrome" = installed Google Chrome (native Windows runs). Empty = Playwright default.
    browser_channel: str = field(default_factory=lambda: _env("NAWA_BROWSER_CHANNEL", "chromium"))
    llm_provider: str = field(default_factory=lambda: _env("NAWA_LLM_PROVIDER", "anthropic"))


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
