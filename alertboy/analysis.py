"""Two-stage news analysis: a free keyword filter, then an LLM call.

The keyword pre-filter exists purely to control cost. Most headlines in a
crypto feed are irrelevant to a trade, and sending all of them to the model
would multiply the API bill for no additional signal.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from anthropic import AsyncAnthropic, AnthropicError

logger = logging.getLogger(__name__)

KEYWORDS = frozenset({
    # Assets
    "bitcoin", "btc", "ethereum", "eth", "crypto", "blockchain", "defi",
    "nft", "stablecoin", "usdt", "usdc", "solana", "sol", "ripple", "xrp",
    "altcoin", "token", "coin", "web3", "binance", "coinbase", "okx",
    # Events
    "etf", "regulation", "ban", "approved", "hack", "exploit", "breach",
    "sec", "cftc", "sanctions", "tariff", "inflation", "fed",
    "interest rate", "mining", "wallet", "exchange", "listing", "delisting",
    # Companies and people that reliably move the market
    "trump", "microstrategy", "blackrock", "grayscale",
    "franklin templeton", "jpmorgan", "goldman",
})

PROMPT = """\
You are a crypto trading signal analyzer. Analyze this news and decide if it \
warrants a trade.

Source: {source}
Title: {title}
Content: {text}

Respond with ONLY valid JSON (no markdown, no extra text):
{{"action":"BUY"|"SELL"|"IGNORE","asset":"BTC"|"ETH"|"IGNORE",\
"confidence":<0.0-1.0>,"reason":"<one sentence>"}}

Rules:
- BUY: clearly bullish (ETF approval, institutional adoption, positive regulation)
- SELL: clearly bearish (ban, hack, negative enforcement)
- IGNORE: ambiguous or not directly actionable
- confidence 0.9+ only for unambiguous major events
- below 0.75 -> set action to IGNORE
- Most news should be IGNORE"""

_FENCE_START = re.compile(r"^```(?:json)?\s*")
_FENCE_END = re.compile(r"\s*```$")


@dataclass(frozen=True)
class Signal:
    action: str
    asset: str
    confidence: float
    reason: str

    @property
    def actionable(self) -> bool:
        return self.action in {"BUY", "SELL"} and self.asset in {"BTC", "ETH"}

    @classmethod
    def ignored(cls, reason: str = "not actionable") -> "Signal":
        return cls("IGNORE", "IGNORE", 0.0, reason)


def is_relevant(title: str, text: str) -> bool:
    """Cheap pre-filter — True means the item is worth an API call."""
    haystack = f"{title} {text[:200]}".lower()
    return any(keyword in haystack for keyword in KEYWORDS)


def _parse_response(raw: str) -> Signal:
    cleaned = _FENCE_END.sub("", _FENCE_START.sub("", raw.strip())).strip()
    payload = json.loads(cleaned)
    return Signal(
        action=payload["action"],
        asset=payload["asset"],
        confidence=float(payload["confidence"]),
        reason=payload["reason"],
    )


class NewsAnalyzer:
    def __init__(self, client: AsyncAnthropic, model: str) -> None:
        self._client = client
        self._model = model

    async def analyze(self, title: str, text: str, source: str) -> Signal:
        """Classify one news item. Never raises — failures become IGNORE."""
        try:
            response = await self._client.messages.create(
                model=self._model,
                max_tokens=120,
                messages=[{
                    "role": "user",
                    "content": PROMPT.format(source=source, title=title, text=text[:400]),
                }],
            )
            return _parse_response(response.content[0].text)
        except AnthropicError as exc:
            logger.warning("Model call failed: %s", exc)
        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            logger.warning("Malformed model response: %s", exc)
        return Signal.ignored("analysis error")
