"""Telegram control panel and the periodic monitoring job."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
from anthropic import AsyncAnthropic
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from . import notifier
from .analysis import NewsAnalyzer, Signal, is_relevant
from .config import Settings
from .market import get_price
from .sources import rss, social
from .storage import (
    count_open,
    load_cooldowns,
    load_positions,
    load_seen_ids,
    load_stats,
    save_cooldowns,
    save_seen_ids,
)
from .trading import evaluate_open_positions, open_position

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)


class BotState:
    """Mutable runtime state shared between the job and the UI handlers."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.monitoring = True
        self.cooldowns: dict[str, datetime] = {}
        self.analyzer: NewsAnalyzer | None = None
        self._anthropic: AsyncAnthropic | None = None

    async def startup(self) -> None:
        self._anthropic = AsyncAnthropic(api_key=self.settings.anthropic_api_key)
        self.analyzer = NewsAnalyzer(self._anthropic, self.settings.model)
        self.cooldowns = load_cooldowns()

    async def shutdown(self) -> None:
        if self._anthropic is not None:
            await self._anthropic.close()
        social.close_driver()

    def on_cooldown(self, asset: str) -> bool:
        last = self.cooldowns.get(asset)
        if last is None:
            return False
        elapsed = (datetime.now(timezone.utc) - last).total_seconds()
        return elapsed < self.settings.trading.cooldown_minutes * 60

    def start_cooldown(self, asset: str) -> None:
        self.cooldowns[asset] = datetime.now(timezone.utc)
        save_cooldowns(self.cooldowns)
        until = (
            datetime.now(timezone.utc)
            + timedelta(minutes=self.settings.trading.cooldown_minutes)
        ).strftime("%H:%M")
        logger.info("Cooldown on %s until %s UTC", asset, until)


# --- Monitoring job --------------------------------------------------------

async def _collect_items(client: httpx.AsyncClient,
                         settings: Settings) -> list[tuple[dict, list[dict]]]:
    batches = await rss.fetch_all(client)
    if settings.enable_truth_social:
        batches.append(({"id": "social", "name": "Truth Social"},
                        await social.fetch_posts()))
    return batches


async def monitoring_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """One monitoring cycle: settle positions, then look for a new signal."""
    state: BotState = context.application.bot_data["state"]
    if not state.monitoring:
        return

    settings = state.settings
    cfg = settings.trading

    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=15) as client:
        stats = load_stats(cfg)

        for position in await evaluate_open_positions(client, cfg):
            await notifier.send(
                context.bot, settings.telegram_chat_id,
                notifier.format_close(position, load_stats(cfg), cfg),
            )

        # One position at a time: no averaging down, no correlated exposure.
        if count_open(load_positions()) >= cfg.max_open_positions:
            logger.info("Cycle skipped — a position is still open")
            return

        seen = load_seen_ids()
        fresh_ids: set[str] = set()
        opened = False

        for source, items in await _collect_items(client, settings):
            if opened:
                break
            for item in items:
                item_id = item.get("id")
                if not item_id:
                    continue
                fresh_ids.add(item_id)
                if item_id in seen:
                    continue

                if not is_relevant(item["title"], item["text"]):
                    continue

                signal: Signal = await state.analyzer.analyze(
                    item["title"], item["text"], source["name"]
                )
                if not signal.actionable or signal.confidence < settings.min_confidence:
                    logger.info("[%s] ignored (%.0f%%): %s",
                                source["id"], signal.confidence * 100, item["title"][:60])
                    continue

                if state.on_cooldown(signal.asset):
                    logger.info("[%s] %s on cooldown", source["id"], signal.asset)
                    continue

                price = await get_price(signal.asset, client)
                if price is None:
                    continue

                state.start_cooldown(signal.asset)
                position = open_position(signal, item, source["name"], price, cfg)
                await notifier.send(
                    context.bot, settings.telegram_chat_id,
                    notifier.format_open(position, cfg),
                )
                opened = True
                break

        seen.update(fresh_ids)
        save_seen_ids(seen)
        logger.info("Cycle done | seen=%d | balance=$%.2f",
                    len(seen), stats["current_balance"])


# --- Telegram UI -----------------------------------------------------------

def _menu_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Start", callback_data="mon_start"),
         InlineKeyboardButton("Stop", callback_data="mon_stop")],
        [InlineKeyboardButton("Statistics", callback_data="stats")],
        [InlineKeyboardButton("Open positions", callback_data="open_pos")],
    ])


def _back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Back to menu", callback_data="menu")]]
    )


def _menu_text(state: BotState) -> str:
    cfg = state.settings.trading
    stats = load_stats(cfg)
    roi = (stats["current_balance"] - cfg.initial_balance) / cfg.initial_balance * 100
    return (
        f"<b>AlertBoy</b> — paper trading\n\n"
        f"Status: {'running' if state.monitoring else 'stopped'}\n"
        f"Balance: <b>${stats['current_balance']:,.2f}</b>  ({roi:+.2f}%)\n"
        f"Poll interval: {state.settings.monitor_interval}s | "
        f"Min confidence: {state.settings.min_confidence:.0%}\n\n"
        f"SL -{cfg.stop_loss_pct:.1%} | TP +{cfg.take_profit_pct:.1%} | "
        f"Timeout {cfg.max_hold_minutes} min\n"
        f"Risk per trade: {cfg.risk_pct:.0%} | Fee: {cfg.commission_rate:.2%} per side"
    )


def _stats_text(state: BotState) -> str:
    cfg = state.settings.trading
    stats = load_stats(cfg)
    closed = [p for p in load_positions() if p["status"] == "closed"]

    total = stats["total_trades"]
    win_rate = stats["winning_trades"] / total * 100 if total else 0.0
    average = stats["total_net_pnl"] / total if total else 0.0
    roi = (stats["current_balance"] - cfg.initial_balance) / cfg.initial_balance * 100

    text = (
        f"<b>Paper trading statistics</b>\n\n"
        f"Starting balance: ${cfg.initial_balance:,.2f}\n"
        f"Current balance:  <b>${stats['current_balance']:,.2f}</b>\n"
        f"ROI:              <b>{roi:+.2f}%</b>\n\n"
        f"Trades:           {total}\n"
        f"Wins:             {stats['winning_trades']}\n"
        f"Losses:           {stats['losing_trades']}\n"
        f"Timeouts:         {stats['timeout_trades']}\n"
        f"Win rate:         {win_rate:.1f}%\n\n"
        f"Gross PnL:        ${stats['total_gross_pnl']:+.2f}\n"
        f"Fees paid:        -${stats['total_commission']:.4f}\n"
        f"Net PnL:          <b>${stats['total_net_pnl']:+.2f}</b>\n"
        f"Average trade:    ${average:+.2f}"
    )

    if closed:
        best = max(closed, key=lambda p: p["net_pnl"])
        worst = min(closed, key=lambda p: p["net_pnl"])
        text += (
            f"\n\nBest:  ${best['net_pnl']:+.2f} ({best['asset']} #{best['id']})"
            f"\nWorst: ${worst['net_pnl']:+.2f} ({worst['asset']} #{worst['id']})"
        )
    return text


def _open_positions_text() -> str:
    positions = [p for p in load_positions() if p["status"] == "open"]
    if not positions:
        return "No open positions."

    now = datetime.now(timezone.utc)
    lines = []
    for p in positions:
        minutes = (now - datetime.fromisoformat(p["time_open"])).total_seconds() / 60
        lines.append(
            f"#{p['id']} {p['action']} {p['asset']} @ ${p['entry_price']:,.2f}\n"
            f"  SL ${p['sl_price']:,.2f} | TP ${p['tp_price']:,.2f} | {minutes:.0f} min"
        )
    return "<b>Open positions</b>\n\n" + "\n\n".join(lines)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    await update.message.reply_text(
        _menu_text(state), reply_markup=_menu_markup(), parse_mode="HTML"
    )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state: BotState = context.application.bot_data["state"]
    query = update.callback_query
    await query.answer()

    if query.data in {"mon_start", "mon_stop", "menu"}:
        if query.data != "menu":
            state.monitoring = query.data == "mon_start"
        await query.edit_message_text(
            _menu_text(state), reply_markup=_menu_markup(), parse_mode="HTML"
        )
    elif query.data == "stats":
        await query.edit_message_text(
            _stats_text(state), reply_markup=_back_markup(), parse_mode="HTML"
        )
    elif query.data == "open_pos":
        await query.edit_message_text(
            _open_positions_text(), reply_markup=_back_markup(), parse_mode="HTML"
        )


def build_application(settings: Settings) -> Application:
    state = BotState(settings)

    async def on_startup(app: Application) -> None:
        await state.startup()
        app.job_queue.run_repeating(
            monitoring_job, interval=settings.monitor_interval,
            first=5, name="monitoring",
        )
        stats = load_stats(settings.trading)
        logger.info("AlertBoy started | balance=$%.2f | interval=%ds",
                    stats["current_balance"], settings.monitor_interval)

    async def on_shutdown(app: Application) -> None:
        await state.shutdown()

    application = (
        Application.builder()
        .token(settings.telegram_token)
        .post_init(on_startup)
        .post_shutdown(on_shutdown)
        .build()
    )
    application.bot_data["state"] = state
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CallbackQueryHandler(on_button))
    return application
