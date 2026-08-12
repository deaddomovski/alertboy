"""Spot price lookup via the public Binance API (no key required)."""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)

TICKER_URL = "https://api.binance.com/api/v3/ticker/price"


async def get_price(symbol: str, client: httpx.AsyncClient) -> float | None:
    """Return the last price of `symbol` against USDT, or None if unavailable.

    Price failures are expected (rate limits, network hiccups) and must never
    interrupt the monitoring loop, so the error is logged and swallowed.
    """
    try:
        response = await client.get(
            TICKER_URL, params={"symbol": f"{symbol}USDT"}, timeout=5
        )
        response.raise_for_status()
        return float(response.json()["price"])
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        logger.warning("Price lookup failed for %s: %s", symbol, exc)
        return None
