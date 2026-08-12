"""Paper-trading engine: position sizing, opening, and exit evaluation.

No real orders are ever placed. Balance, fees and PnL are simulated so that a
strategy can be measured over weeks without risking capital.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

import httpx

from .analysis import Signal
from .config import TradingConfig
from .market import get_price
from .storage import load_positions, load_stats, save_positions, save_stats

logger = logging.getLogger(__name__)


def plan_position(balance: float, entry_price: float, action: str,
                  cfg: TradingConfig) -> dict:
    """Derive position size and exit levels from the risk budget.

    Risking `risk_pct` of the balance behind a `stop_loss_pct` stop means the
    notional size must be `risk / stop_loss_pct` for the stop to cost exactly
    the intended amount.
    """
    risk_usd = balance * cfg.risk_pct
    position_usd = risk_usd / cfg.stop_loss_pct
    long = action == "BUY"

    return {
        "risk_usd": round(risk_usd, 2),
        "position_usd": round(position_usd, 2),
        "sl_price": round(
            entry_price * (1 - cfg.stop_loss_pct) if long
            else entry_price * (1 + cfg.stop_loss_pct), 4),
        "tp_price": round(
            entry_price * (1 + cfg.take_profit_pct) if long
            else entry_price * (1 - cfg.take_profit_pct), 4),
        "commission_open": round(position_usd * cfg.commission_rate, 4),
    }


def open_position(signal: Signal, item: dict, source_name: str,
                  price: float, cfg: TradingConfig) -> dict:
    """Record a new simulated position and charge the entry commission."""
    stats = load_stats(cfg)
    positions = load_positions()
    plan = plan_position(stats["current_balance"], price, signal.action, cfg)

    position = {
        "id": str(uuid.uuid4())[:8],
        "time_open": datetime.now(timezone.utc).isoformat(),
        "source": source_name,
        "news": item["title"][:120],
        "news_link": item.get("link", ""),
        "action": signal.action,
        "asset": signal.asset,
        "confidence": signal.confidence,
        "reason": signal.reason,
        "entry_price": price,
        "balance_before": stats["current_balance"],
        "status": "open",
        **plan,
        # Filled in on close:
        "exit_price": None,
        "time_close": None,
        "minutes_open": None,
        "commission_close": None,
        "gross_pnl": None,
        "net_pnl": None,
        "balance_after": None,
        "close_reason": None,
    }

    stats["current_balance"] -= plan["commission_open"]
    positions.append(position)
    save_positions(positions)
    save_stats(stats)

    logger.info(
        "OPEN %s %s @ %s | size=$%.0f risk=$%.2f",
        position["action"], position["asset"], price,
        plan["position_usd"], plan["risk_usd"],
    )
    return position


def _gross_pnl(position: dict, exit_price: float) -> float:
    entry = position["entry_price"]
    direction = 1 if position["action"] == "BUY" else -1
    return direction * (exit_price - entry) / entry * position["position_usd"]


def close_position(position: dict, exit_price: float, reason: str,
                   stats: dict, cfg: TradingConfig) -> dict:
    """Settle a position in place and fold the result into the statistics."""
    now = datetime.now(timezone.utc)
    minutes = (now - datetime.fromisoformat(position["time_open"])).total_seconds() / 60

    commission_close = position["position_usd"] * cfg.commission_rate
    gross = _gross_pnl(position, exit_price)
    net = gross - commission_close
    # The entry commission was already deducted when the position was opened.
    new_balance = stats["current_balance"] + net

    position.update({
        "exit_price": round(exit_price, 4),
        "time_close": now.isoformat(),
        "minutes_open": round(minutes, 1),
        "commission_close": round(commission_close, 4),
        "gross_pnl": round(gross, 4),
        "net_pnl": round(net, 4),
        "balance_after": round(new_balance, 4),
        "close_reason": reason,
        "status": "closed",
    })

    stats["current_balance"] = round(new_balance, 4)
    stats["total_trades"] += 1
    stats["total_gross_pnl"] += gross
    stats["total_commission"] += commission_close + position["commission_open"]
    stats["total_net_pnl"] += net

    if reason == "TP":
        stats["winning_trades"] += 1
    elif reason == "SL":
        stats["losing_trades"] += 1
    else:
        stats["timeout_trades"] += 1
        stats["winning_trades" if net > 0 else "losing_trades"] += 1

    logger.info(
        "CLOSE-%s #%s %s %s entry=%s exit=%s net=%+.2f balance=$%.2f",
        reason, position["id"], position["action"], position["asset"],
        position["entry_price"], exit_price, net, new_balance,
    )
    return position


def _exit_reason(position: dict, price: float, minutes_open: float,
                 cfg: TradingConfig) -> tuple[str, float] | None:
    """Return (reason, exit_price) if the position should close now."""
    long = position["action"] == "BUY"
    hit_tp = price >= position["tp_price"] if long else price <= position["tp_price"]
    hit_sl = price <= position["sl_price"] if long else price >= position["sl_price"]

    if hit_tp:
        return "TP", position["tp_price"]
    if hit_sl:
        return "SL", position["sl_price"]
    if minutes_open >= cfg.max_hold_minutes:
        return "TIMEOUT", price
    return None


async def evaluate_open_positions(client: httpx.AsyncClient,
                                  cfg: TradingConfig) -> list[dict]:
    """Check every open position against live price. Returns those closed."""
    positions = load_positions()
    open_positions = [p for p in positions if p["status"] == "open"]
    if not open_positions:
        return []

    stats = load_stats(cfg)
    closed: list[dict] = []
    now = datetime.now(timezone.utc)

    for position in open_positions:
        price = await get_price(position["asset"], client)
        if price is None:
            continue

        minutes = (now - datetime.fromisoformat(position["time_open"])).total_seconds() / 60
        outcome = _exit_reason(position, price, minutes, cfg)
        if outcome is None:
            continue

        reason, exit_price = outcome
        closed.append(close_position(position, exit_price, reason, stats, cfg))

    if closed:
        save_positions(positions)
        save_stats(stats)
    return closed
