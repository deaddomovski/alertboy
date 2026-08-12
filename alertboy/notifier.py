"""Telegram message formatting and delivery."""

from __future__ import annotations

import logging

from telegram import Bot
from telegram.error import TelegramError

from .config import TradingConfig

logger = logging.getLogger(__name__)


async def send(bot: Bot, chat_id: str, text: str) -> None:
    """Deliver a message, logging rather than raising on failure."""
    try:
        await bot.send_message(
            chat_id=chat_id, text=text, parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except TelegramError as exc:
        logger.error("Telegram delivery failed: %s", exc)


def format_open(position: dict, cfg: TradingConfig) -> str:
    side = "LONG" if position["action"] == "BUY" else "SHORT"
    balance_before = position["balance_before"]
    balance_after = balance_before - position["commission_open"]

    message = (
        f"<b>OPENED — {side} {position['asset']}USDT</b>  #{position['id']}\n\n"
        f"Source: {position['source']}\n"
        f"{position['news']}\n\n"
        f"Model: {position['reason']}\n"
        f"Confidence: <b>{position['confidence']:.0%}</b>\n\n"
        f"Entry:        <b>${position['entry_price']:,.2f}</b>\n"
        f"Stop loss:    ${position['sl_price']:,.2f}  (-{cfg.stop_loss_pct:.1%})\n"
        f"Take profit:  ${position['tp_price']:,.2f}  (+{cfg.take_profit_pct:.1%})\n\n"
        f"Size:         ${position['position_usd']:,.0f}\n"
        f"Risk:         ${position['risk_usd']:.2f} ({cfg.risk_pct:.0%} of balance)\n"
        f"Fee:          ${position['commission_open']:.4f}\n"
        f"Balance:      ${balance_before:,.2f} -> ${balance_after:,.2f}\n"
        f"Timeout:      {cfg.max_hold_minutes} min"
    )
    if position.get("news_link"):
        message += f"\n<a href='{position['news_link']}'>Read source</a>"
    return message


def format_close(position: dict, stats: dict, cfg: TradingConfig) -> str:
    net = position["net_pnl"]
    marker = "WIN" if net >= 0 else "LOSS"
    roi = (stats["current_balance"] - cfg.initial_balance) / cfg.initial_balance * 100

    return (
        f"<b>CLOSED — {position['close_reason']} ({marker})</b>  #{position['id']}\n\n"
        f"{position['action']} {position['asset']}USDT\n"
        f"{position['news'][:100]}\n\n"
        f"Entry:        ${position['entry_price']:,.2f}\n"
        f"Exit:         ${position['exit_price']:,.2f}\n"
        f"Held:         {position['minutes_open']:.0f} min\n\n"
        f"Gross PnL:    ${position['gross_pnl']:+.2f}\n"
        f"Fee:          -${position['commission_close']:.4f}\n"
        f"Net PnL:      <b>${net:+.2f}</b>\n\n"
        f"Balance:      ${position['balance_before']:,.2f} -> "
        f"<b>${position['balance_after']:,.2f}</b>\n"
        f"Total ROI:    {roi:+.2f}%"
    )
