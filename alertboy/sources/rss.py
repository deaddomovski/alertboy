"""RSS/Atom news collection."""

from __future__ import annotations

import asyncio
import logging
import re

import feedparser
import httpx

from ..config import RSS_SOURCES

logger = logging.getLogger(__name__)

MAX_ENTRIES_PER_FEED = 20
MAX_SUMMARY_CHARS = 800

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text: str) -> str:
    return _TAG_RE.sub(" ", text).strip()


def _entry_to_item(entry: dict) -> dict:
    summary = entry.get("summary") or ""
    if not summary and entry.get("content"):
        summary = entry["content"][0].get("value", "")
    return {
        "id": entry.get("id") or entry.get("link") or entry.get("title", ""),
        "title": strip_html(entry.get("title", "")),
        "text": strip_html(summary)[:MAX_SUMMARY_CHARS],
        "link": entry.get("link", ""),
    }


async def fetch_feed(url: str, client: httpx.AsyncClient) -> list[dict]:
    """Fetch and parse a single feed. Returns an empty list on any failure."""
    try:
        response = await client.get(url, timeout=12, follow_redirects=True)
        feed = feedparser.parse(response.text)
    except httpx.HTTPError as exc:
        logger.warning("RSS fetch failed for %s: %s", url, exc)
        return []
    return [_entry_to_item(e) for e in feed.entries[:MAX_ENTRIES_PER_FEED]]


async def fetch_all(client: httpx.AsyncClient) -> list[tuple[dict, list[dict]]]:
    """Poll every configured feed concurrently.

    Returns pairs of (source, items). Feeds that raised are reported as empty
    so one broken publisher cannot stall the cycle.
    """
    results = await asyncio.gather(
        *(fetch_feed(src["url"], client) for src in RSS_SOURCES),
        return_exceptions=True,
    )
    pairs: list[tuple[dict, list[dict]]] = []
    for source, items in zip(RSS_SOURCES, results):
        if isinstance(items, BaseException):
            logger.warning("Feed %s raised: %s", source["id"], items)
            items = []
        pairs.append((source, items))
    return pairs
