"""Multi-source ingestion: OpenRouter, Hacker News, provider RSS, Reddit, X list.

Every source is best-effort: a failure logs a warning and returns an empty
result so one flaky upstream never breaks the pipeline.
"""
import asyncio
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from . import config
from .adapters.base import non_chat_family, stated_non_chat

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    if not isinstance(text, str):
        return ""
    return html.unescape(_TAG_RE.sub(" ", text)).strip()


def _get(url: str, **kwargs) -> requests.Response:
    headers = kwargs.pop("headers", {})
    headers.setdefault("User-Agent", config.USER_AGENT)
    return requests.get(url, headers=headers, timeout=config.HTTP_TIMEOUT, **kwargs)


def _int_value(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _supports_vision(raw: dict):
    """True/False only when metadata states input modalities; else None."""
    arch = raw.get("architecture")
    if isinstance(arch, dict):
        mods = arch.get("input_modalities")
        if isinstance(mods, list) and mods:
            return "image" in mods
    return None


def fetch_openrouter_free_models() -> list[dict]:
    """Return every currently listed :free model with real metadata."""
    try:
        resp = _get(config.OPENROUTER_MODELS_URL)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("unexpected OpenRouter response shape")
        data = payload["data"]
    except (requests.RequestException, ValueError) as exc:
        log.warning("OpenRouter models fetch failed: %s", exc)
        return []

    models = []
    for m in data:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        if not isinstance(mid, str) or "/" not in mid or not mid.endswith(":free"):
            continue
        # provider_models is the Router chat chain: a stated non-chat
        # type/output or guard/music family never enters it.
        if stated_non_chat(m) or non_chat_family(mid):
            continue
        params = m.get("supported_parameters")
        if not isinstance(params, list):
            params = []
        name = m.get("name")
        models.append(
            {
                "id": mid,
                "provider": mid.split("/", 1)[0],
                "model_id": mid.split("/", 1)[-1].removesuffix(":free"),
                "name": name if isinstance(name, str) else mid,
                "context_length": _int_value(m.get("context_length")),
                "supports_tools": "tools" in params,
                "supports_vision": _supports_vision(m),
                "created": _int_value(m.get("created")),
            }
        )
    log.info("OpenRouter: %d free models listed", len(models))
    return models


def fetch_hn_posts() -> list[dict]:
    """Recent HN stories mentioning free credits / tiers / promos."""
    cutoff = int(time.time()) - config.HN_LOOKBACK_HOURS * 3600
    items, seen_ids = [], set()
    for query in config.HN_QUERIES:
        try:
            resp = _get(
                config.HN_SEARCH_URL,
                params={
                    "query": query,
                    "tags": "story",
                    "numericFilters": f"created_at_i>{cutoff}",
                    "hitsPerPage": 30,
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("hits"), list):
                raise ValueError("unexpected HN response shape")
            hits = payload["hits"]
        except (requests.RequestException, ValueError) as exc:
            log.warning("HN query %r failed: %s", query, exc)
            continue
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            hid = hit.get("objectID")
            if not hid or hid in seen_ids:
                continue
            seen_ids.add(hid)
            url = hit.get("url")
            items.append(
                {
                    "id": f"hn:{hid}",
                    "source": "hackernews",
                    "title": hit.get("title") if isinstance(hit.get("title"), str) else "",
                    "url": url if isinstance(url, str) and url else f"https://news.ycombinator.com/item?id={hid}",
                    "text": _strip_html(hit.get("story_text")),
                    "ts": _int_value(hit.get("created_at_i"), int(time.time())),
                }
            )
    log.info("HN: %d candidate stories", len(items))
    return items


def _parse_date(value: str) -> int | None:
    value = value.strip()
    try:
        return int(parsedate_to_datetime(value).timestamp())
    except (TypeError, ValueError, IndexError):
        pass
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return None


def _entry_ts(entry: ET.Element) -> int:
    now = int(time.time())
    for tag in ("{*}pubDate", "{*}date", "{*}published", "{*}updated"):
        raw = entry.findtext(tag)
        if raw:
            ts = _parse_date(raw)
            if ts:
                return min(ts, now)
    return now


def _parse_feed(xml_text: str, source: str) -> list[dict]:
    head = xml_text.lstrip()[:600].lower()
    if not any(tag in head for tag in ("<rss", "<feed", "<rdf")):
        raise ET.ParseError("response is not an RSS/Atom document")
    root = ET.fromstring(xml_text)
    entries = root.findall(".//{*}item") or root.findall(".//{*}entry")
    items = []
    for entry in entries[:20]:
        title = entry.findtext("{*}title") or ""
        link = (entry.findtext("{*}link") or "").strip()
        if not link:
            for link_el in entry.findall("{*}link"):
                href = link_el.get("href", "")
                if href and link_el.get("rel", "alternate") == "alternate":
                    link = href.strip()
                    break
        desc = (
            entry.findtext("{*}description")
            or entry.findtext("{*}summary")
            or entry.findtext("{*}content")
            or ""
        )
        items.append(
            {
                "id": f"rss:{source}:{link or title}",
                "source": f"rss:{source}",
                "title": _strip_html(title),
                "url": link,
                "text": _strip_html(desc)[:2000],
                "ts": _entry_ts(entry),
            }
        )
    return items


def fetch_rss_posts() -> list[dict]:
    items = []
    for source, url in config.RSS_FEEDS:
        try:
            resp = _get(url)
            resp.raise_for_status()
            items.extend(_parse_feed(resp.text, source))
        except (requests.RequestException, ET.ParseError) as exc:
            log.warning("RSS feed %s failed: %s", source, exc)
    log.info("RSS: %d entries", len(items))
    return items


def fetch_reddit_posts() -> list[dict]:
    """Reddit JSON feeds with a custom UA; back off silently on 429/403."""
    items = []
    for sub in config.REDDIT_SUBREDDITS:
        url = f"https://www.reddit.com/r/{sub}/new.json?limit={config.REDDIT_PAGE_LIMIT}"
        try:
            resp = _get(url, headers={"User-Agent": config.USER_AGENT})
            if resp.status_code in (429, 403):
                log.warning("Reddit r/%s blocked (%d); skipping", sub, resp.status_code)
                continue
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict):
                raise ValueError("unexpected Reddit response shape")
            data = payload.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("children"), list):
                raise ValueError("unexpected Reddit response shape")
            children = data["children"]
        except (requests.RequestException, ValueError) as exc:
            log.warning("Reddit r/%s failed: %s", sub, exc)
            continue
        for child in children:
            if not isinstance(child, dict) or not isinstance(child.get("data"), dict):
                continue
            post = child["data"]
            pid = post.get("id")
            if not pid:
                continue
            url = post.get("url")
            permalink = post.get("permalink")
            if not isinstance(url, str) or not url:
                url = f"https://www.reddit.com{permalink if isinstance(permalink, str) else ''}"
            items.append(
                {
                    "id": f"reddit:{pid}",
                    "source": f"reddit:{sub}",
                    "title": post.get("title") if isinstance(post.get("title"), str) else "",
                    "url": url,
                    "text": (post.get("selftext") or "")[:2000] if isinstance(post.get("selftext"), str) else "",
                    "ts": _int_value(post.get("created_utc"), int(time.time())),
                }
            )
    log.info("Reddit: %d posts", len(items))
    return items


async def _fetch_x_list_async(list_id: str, auth_token: str, ct0: str, proxy: str) -> list[dict]:
    from twikit import Client

    client = Client("en-US", proxy=proxy or None)
    client.set_cookies({"auth_token": auth_token, "ct0": ct0})
    tweets = await client.get_list_tweets(list_id, count=40)
    items = []
    for tweet in tweets:
        text = getattr(tweet, "text", "") or ""
        urls = []
        for u in getattr(tweet, "urls", []) or []:
            expanded = u.get("expanded_url") if isinstance(u, dict) else getattr(u, "expanded_url", "")
            if expanded:
                urls.append(expanded)
        ts = int(time.time())
        created = getattr(tweet, "created_at", None)
        if created is not None:
            try:
                ts = int(created.timestamp())
            except (AttributeError, TypeError, ValueError, OSError):
                pass
        items.append(
            {
                "id": f"x:{tweet.id}",
                "source": "x_list",
                "title": text[:120],
                "url": urls[0] if urls else f"https://x.com/i/status/{tweet.id}",
                "text": text,
                "ts": ts,
            }
        )
    return items


def fetch_x_list_posts() -> list[dict]:
    """Optional focused X List read. Never fatal: missing creds, rate limits,
    twikit changes, or network issues all degrade to an empty list."""
    auth_token = config.env("TWITTER_AUTH_TOKEN")
    ct0 = config.env("TWITTER_CT0")
    list_id = config.env("X_LIST_ID")
    proxy = config.env("X_PROXY_URL")
    if not (auth_token and ct0 and list_id):
        log.info("X list skipped: credentials or X_LIST_ID not configured")
        return []
    try:
        items = asyncio.run(_fetch_x_list_async(list_id, auth_token, ct0, proxy))
        log.info("X list: %d tweets", len(items))
        return items
    except Exception as exc:  # noqa: BLE001 - X must never break the pipeline
        log.warning("X list fetch failed (non-fatal): %s", exc)
        return []


_MSG_RE = re.compile(r'data-post="([A-Za-z0-9_]+)/(\d+)"')
_TG_TEXT_RE = re.compile(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
_TG_TIME_RE = re.compile(r'<time datetime="([^"]+)"')
_TG_HREF_RE = re.compile(r'href="(https?://[^"]+)"')


def _parse_telegram_page(html_text: str, channel: str) -> list[dict]:
    """Parse a t.me/s/<channel> preview page into post dicts.

    Splits on each message's data-post anchor; the message text and its
    <time> live in the chunk that follows it. Messages without text
    (bare photo/video, service notes) carry nothing the keyword gate can
    match, so they are skipped.
    """
    items = []
    parts = _MSG_RE.split(html_text)
    for i in range(1, len(parts), 3):
        ch, mid, chunk = parts[i], parts[i + 1], parts[i + 2]
        # t.me usernames are case-insensitive in URLs but data-post carries
        # the canonical case (e.g. "Runcomputer"); a config entry in another
        # case must not silently yield zero posts (2026-12-16 finding).
        if ch.lower() != channel.lower():
            continue
        text_m = _TG_TEXT_RE.search(chunk)
        text = _strip_html(text_m.group(1))[:2000] if text_m else ""
        if not text:
            continue
        # _strip_html drops hrefs, so a hyperlink-only claim URL ("claim
        # here") would never reach the extractor and the deal would die at
        # the allowlist gate. Append unique non-t.me link targets to the
        # text so the provider URL survives.
        if text_m:
            seen_urls = []
            for href in _TG_HREF_RE.findall(text_m.group(1)):
                host = href.split("/")[2].lower() if "://" in href else ""
                if host in ("t.me", "telegram.me") or href in seen_urls:
                    continue
                seen_urls.append(href)
            if seen_urls:
                text = (text + " " + " ".join(seen_urls))[:2000]
        time_m = _TG_TIME_RE.search(chunk)
        ts = _parse_date(time_m.group(1)) if time_m else int(time.time())
        items.append(
            {
                "id": f"tg:{channel}:{mid}",
                "source": f"telegram:{channel}",
                "title": text[:120],
                "url": f"https://t.me/{channel}/{mid}",
                "text": text,
                "ts": ts or int(time.time()),
            }
        )
    return items


def fetch_telegram_posts() -> list[dict]:
    """Public t.me/s/<channel> preview pages — no login, no credentials.

    Verified 2026-12-11: the plain VibeRadar User-Agent gets HTTP 200
    with the latest ~20 posts per channel. Best-effort like every other
    source: a failure logs a warning and returns an empty list.
    """
    items = []
    for channel in config.TELEGRAM_CHANNELS:
        url = f"https://t.me/s/{channel}"
        try:
            resp = _get(url)
            if resp.status_code != 200:
                log.warning("Telegram @%s -> %s; skipping", channel, resp.status_code)
                continue
            items.extend(_parse_telegram_page(resp.text, channel))
        except requests.RequestException as exc:
            log.warning("Telegram @%s failed: %s", channel, exc)
    log.info("Telegram: %d posts", len(items))
    return items


def collect_posts(seen_ids=None) -> list[dict]:
    posts = (fetch_hn_posts() + fetch_rss_posts() + fetch_reddit_posts()
             + fetch_x_list_posts() + fetch_telegram_posts())
    # Drop already-seen posts BEFORE the per-run cap: with ~14 source
    # queues and a daily sweep cadence, seen posts otherwise occupy the
    # 40 slots and unseen bursts fall off permanently (2026-12-16 audit).
    # prefilter keeps its own dedup as a backstop.
    if seen_ids:
        posts = [p for p in posts if p["id"] not in seen_ids]
    # Round-robin across sources so one prolific feed cannot starve the others
    # when the per-run cap truncates the list.
    by_source: dict[str, list[dict]] = {}
    for post in posts:
        by_source.setdefault(post["source"], []).append(post)
    queues = list(by_source.values())
    for queue in queues:
        queue.sort(key=lambda p: p.get("ts", 0), reverse=True)
    merged = []
    while queues:
        remaining = []
        for queue in queues:
            merged.append(queue.pop(0))
            if queue:
                remaining.append(queue)
        queues = remaining
    return merged[: config.MAX_POSTS_PER_RUN]