"""JSON-file persistence for state that must survive a restart.

Every reader degrades gracefully: a missing or corrupted file yields an empty
value instead of crashing the bot mid-cycle.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    CACHE_FILE,
    COOLDOWNS_FILE,
    POSITIONS_FILE,
    STATS_FILE,
    TradingConfig,
)

logger = logging.getLogger(__name__)

MAX_CACHED_IDS = 3000


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


# --- Seen-news cache -------------------------------------------------------

def load_seen_ids() -> set[str]:
    return set(_read_json(CACHE_FILE, []))


def save_seen_ids(ids: set[str]) -> None:
    _write_json(CACHE_FILE, list(ids)[-MAX_CACHED_IDS:])


# --- Cooldowns -------------------------------------------------------------

def load_cooldowns() -> dict[str, datetime]:
    raw = _read_json(COOLDOWNS_FILE, {})
    result: dict[str, datetime] = {}
    for asset, iso in raw.items():
        try:
            result[asset] = datetime.fromisoformat(iso)
        except ValueError:
            logger.warning("Dropping malformed cooldown for %s", asset)
    return result


def save_cooldowns(cooldowns: dict[str, datetime]) -> None:
    _write_json(COOLDOWNS_FILE, {k: v.isoformat() for k, v in cooldowns.items()})


# --- Positions -------------------------------------------------------------

def load_positions() -> list[dict]:
    return _read_json(POSITIONS_FILE, [])


def save_positions(positions: list[dict]) -> None:
    _write_json(POSITIONS_FILE, positions)


def count_open(positions: list[dict]) -> int:
    return sum(1 for p in positions if p["status"] == "open")


# --- Statistics ------------------------------------------------------------

def _blank_stats(initial_balance: float) -> dict:
    return {
        "initial_balance": initial_balance,
        "current_balance": initial_balance,
        "total_trades": 0,
        "winning_trades": 0,
        "losing_trades": 0,
        "timeout_trades": 0,
        "total_gross_pnl": 0.0,
        "total_commission": 0.0,
        "total_net_pnl": 0.0,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }


def load_stats(trading: TradingConfig) -> dict:
    stats = _read_json(STATS_FILE, None)
    if stats is None:
        stats = _blank_stats(trading.initial_balance)
        save_stats(stats)
    return stats


def save_stats(stats: dict) -> None:
    _write_json(STATS_FILE, stats)
