# AlertBoy

A news-driven crypto **paper-trading** simulator. It watches financial news
feeds in real time, asks a language model whether a headline is tradeable, and
simulates the resulting trade with realistic risk management and exchange fees.

No real orders are ever placed. The goal is to measure whether a
"trade the headline" strategy survives contact with fees and slippage.

## How it works

```
RSS feeds ──┐
            ├──> keyword filter ──> Claude (BUY/SELL/IGNORE + confidence)
social ─────┘         (free)                        │
                                                    v
                                        paper-trading engine
                                    (sizing, SL, TP, fees, timeout)
                                                    │
                                                    v
                                        Telegram control panel
```

1. **Collect.** Six RSS/Atom feeds are polled concurrently every 60 seconds.
   An optional Selenium source scrapes a public social profile that renders
   posts client-side.
2. **Pre-filter.** A keyword check discards headlines with no crypto relevance
   *before* any paid API call. Most items never reach the model, which is what
   keeps the running cost near zero.
3. **Classify.** Surviving items go to Claude, which returns strict JSON:
   action, asset, confidence and a one-sentence rationale. Anything below the
   confidence threshold is dropped.
4. **Simulate.** A signal opens one paper position. Size is derived from the
   risk budget, not picked by hand — risking 2% of the balance behind a 1% stop
   implies a position of `balance * 0.02 / 0.01`. Entry and exit commissions
   are charged at the taker rate.
5. **Settle.** Each cycle re-prices open positions and closes them on take
   profit, stop loss, or a hard time limit. News edge decays fast, so a
   position that has not resolved in five minutes is closed at market.

## Risk rules

| Rule | Value | Reason |
|---|---|---|
| Risk per trade | 2% of balance | Survives a losing streak |
| Stop loss | -1.0% | |
| Take profit | +0.8% | Realistic inside a 5-minute window |
| Max hold | 5 min | News edge is short-lived |
| Open positions | 1 | No averaging down, no correlated exposure |
| Commission | 0.05% per side | Taker fee, charged on entry *and* exit |
| Cooldown | 60 min per asset | The same story appears in several feeds |

## Setup

```bash
git clone https://github.com/deaddomovski/alertboy.git
cd alertboy
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env      # then fill in your tokens
python -m alertboy
```

Send `/start` to your bot to get the control panel: start/stop monitoring,
current statistics, and open positions.

## Configuration

All settings come from `.env` — see `.env.example`. Nothing is hard-coded, and
the app refuses to start with a clear message if a required key is missing.

## Project layout

```
alertboy/
├── config.py          # settings from environment, risk parameters
├── storage.py         # JSON persistence that survives a restart
├── market.py          # spot price via the public Binance API
├── analysis.py        # keyword pre-filter + LLM classification
├── trading.py         # position sizing, PnL, exit rules
├── notifier.py        # Telegram message formatting
├── bot.py             # control panel and the monitoring job
└── sources/
    ├── rss.py         # concurrent feed polling
    └── social.py      # optional Selenium scraper
```

## Notes on design

**Failures are contained.** A dead feed, a rate-limited price endpoint or a
malformed model response degrades that one item — the cycle continues. An
unattended bot that crashes on the first network hiccup is useless.

**State is on disk.** Balance, open positions, cooldowns and the seen-news
cache are written as JSON, so a restart does not reopen closed trades or
re-alert on old headlines.

**The browser is isolated.** Selenium is blocking, so it runs in a worker
thread via `asyncio.to_thread` and never stalls the event loop.

## Disclaimer

This is a simulator built to study a strategy, not investment advice and not a
trading system. Paper results do not include slippage, order-book depth or
outages, all of which make live results worse.

## License

MIT
