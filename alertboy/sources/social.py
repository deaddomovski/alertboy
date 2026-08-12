"""Optional Selenium-based scraper for a public social media profile.

Disabled by default (`ENABLE_TRUTH_SOCIAL=false`). The site renders posts
client-side, so a headless browser is required — plain HTTP returns an empty
shell. The driver is created lazily and reused across cycles, because starting
Chrome costs several seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

from ..config import TRUTH_CACHE_FILE

logger = logging.getLogger(__name__)

PROFILE_URL = "https://truthsocial.com/@realDonaldTrump"
POST_SELECTOR = "article, div[role='article'], [data-testid='post']"
MAX_POSTS_PER_CYCLE = 8
MAX_CACHED_POSTS = 500

_driver: webdriver.Chrome | None = None


def _build_driver() -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    for flag in (
        "--headless=new",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--disable-blink-features=AutomationControlled",
    ):
        options.add_argument(flag)
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    driver = webdriver.Chrome(
        service=Service(ChromeDriverManager().install()), options=options
    )
    driver.execute_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    return driver


def _ensure_driver() -> bool:
    """Return True when a usable driver is available, restarting a dead one."""
    global _driver
    if _driver is not None:
        try:
            _ = _driver.title
            return True
        except WebDriverException:
            logger.info("Chrome session died, restarting")
            close_driver()

    try:
        _driver = _build_driver()
        return True
    except WebDriverException as exc:
        logger.error("Cannot start Chrome: %s", exc)
        return False


def close_driver() -> None:
    global _driver
    if _driver is not None:
        try:
            _driver.quit()
        except WebDriverException:
            pass
        _driver = None


def _load_cache() -> set[str]:
    try:
        return set(json.loads(TRUTH_CACHE_FILE.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return set()


def _save_cache(cache: set[str]) -> None:
    TRUTH_CACHE_FILE.write_text(
        json.dumps(list(cache)[-MAX_CACHED_POSTS:]), encoding="utf-8"
    )


def _scrape() -> list[dict]:
    """Blocking scrape. Runs in a worker thread, never on the event loop."""
    if not _ensure_driver():
        return []

    items: list[dict] = []
    try:
        _driver.get(PROFILE_URL)
        try:
            WebDriverWait(_driver, 12).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, POST_SELECTOR))
            )
        except WebDriverException:
            logger.warning("Profile did not render — likely rate-limited")
            return []

        # Posts load lazily; two scrolls are enough for the visible batch.
        for _ in range(2):
            _driver.execute_script("window.scrollBy(0, 1200);")
            time.sleep(1.5)

        cache = _load_cache()
        seen_now: set[str] = set()

        for post in _driver.find_elements(By.CSS_SELECTOR, POST_SELECTOR)[:MAX_POSTS_PER_CYCLE]:
            try:
                text = post.text.strip()
                if len(text) < 20:
                    continue
                links = post.find_elements(By.CSS_SELECTOR, 'a[href*="/posts/"]')
                link = links[0].get_attribute("href") if links else ""
                post_id = link.split("/posts/")[-1].split("?")[0] if link else text[:40]

                seen_now.add(post_id)
                if post_id in cache:
                    continue

                items.append({
                    "id": f"social_{post_id}",
                    "title": " ".join(text.splitlines()[:3])[:200],
                    "text": text[:600],
                    "link": link,
                })
            except WebDriverException:
                continue

        cache.update(seen_now)
        _save_cache(cache)
        logger.info("Social source: %d new posts", len(items))
    except WebDriverException as exc:
        logger.error("Scrape failed: %s", exc)

    return items


async def fetch_posts() -> list[dict]:
    """Async wrapper — offloads the blocking driver call to a thread."""
    return await asyncio.to_thread(_scrape)
