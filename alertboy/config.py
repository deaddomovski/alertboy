"""Application configuration, loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
DATA_DIR.mkdir(exist_ok=True)


class ConfigError(RuntimeError):
    """Raised when a required environment variable is missing."""


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(
            f"{name} is not set. Copy .env.example to .env and fill it in."
        )
    return value


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class TradingConfig:
    """Paper-trading risk parameters.

    The position size is derived from the risk budget rather than set directly:
    risking `risk_pct` of the balance with a `stop_loss_pct` stop implies a
    position of `balance * risk_pct / stop_loss_pct`.
    """

    initial_balance: float = 1000.0
    risk_pct: float = 0.02
    stop_loss_pct: float = 0.010
    take_profit_pct: float = 0.008
    commission_rate: float = 0.0005
    max_hold_minutes: int = 5
    max_open_positions: int = 1
    cooldown_minutes: int = 60


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    telegram_chat_id: str
    anthropic_api_key: str
    model: str = "claude-haiku-4-5-20251001"
    min_confidence: float = 0.75
    monitor_interval: int = 60
    enable_truth_social: bool = False
    trading: TradingConfig = field(default_factory=TradingConfig)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            telegram_token=_required("TELEGRAM_TOKEN"),
            telegram_chat_id=_required("TELEGRAM_CHAT_ID"),
            anthropic_api_key=_required("ANTHROPIC_API_KEY"),
            model=os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
            min_confidence=float(os.getenv("MIN_CONFIDENCE", "0.75")),
            monitor_interval=int(os.getenv("MONITOR_INTERVAL", "60")),
            enable_truth_social=_flag("ENABLE_TRUTH_SOCIAL", False),
        )


# News sources polled every cycle.
RSS_SOURCES: list[dict[str, str]] = [
    {"id": "cointelegraph", "name": "CoinTelegraph", "url": "https://cointelegraph.com/rss"},
    {"id": "coindesk", "name": "CoinDesk", "url": "https://www.coindesk.com/arc/outboundfeeds/rss/"},
    {"id": "decrypt", "name": "Decrypt", "url": "https://decrypt.co/feed"},
    {"id": "beincrypto", "name": "BeInCrypto", "url": "https://beincrypto.com/feed/"},
    {"id": "investing", "name": "Investing.com", "url": "https://www.investing.com/rss/news_301.rss"},
    {
        "id": "sec",
        "name": "SEC EDGAR",
        "url": "https://www.sec.gov/cgi-bin/browse-edgar"
               "?action=getcurrent&type=&dateb=&owner=include&count=10&output=atom",
    },
]

CACHE_FILE = DATA_DIR / "seen_news.json"
POSITIONS_FILE = DATA_DIR / "positions.json"
STATS_FILE = DATA_DIR / "stats.json"
COOLDOWNS_FILE = DATA_DIR / "cooldowns.json"
TRUTH_CACHE_FILE = DATA_DIR / "truth_cache.json"
LOG_FILE = DATA_DIR / "alertboy.log"
