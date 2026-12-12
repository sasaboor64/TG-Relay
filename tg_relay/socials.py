"""Look up a token's project links (Shrine / launchpad metadata, then DexScreener)."""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

URL_PREFIXES = ("https://", "http://")
HEADERS = {"User-Agent": "token-relay/2.0", "Accept": "application/json"}
ALIASES = {
    "Website": ("website", "website_url", "external_url", "homepage"),
    "X/Twitter": ("twitter", "x", "twitter_url", "x_url"),
    "Telegram": ("telegram", "telegram_url", "telegram_group"),
}


def extract_links(data) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    sources = [data] + [data[k] for k in ("metadata", "socials", "links", "data", "extensions")
                        if isinstance(data.get(k), dict)]
    result: dict[str, str] = {}
    for label, keys in ALIASES.items():
        for source in sources:
            value = next((source[k] for k in keys
                          if isinstance(source.get(k), str) and source[k].startswith(URL_PREFIXES)),
                         None)
            if value:
                result[label] = value
                break
    return result


def extract_dexscreener(data) -> dict[str, str]:
    pairs = (data.get("pairs") or []) if isinstance(data, dict) else []
    for pair in pairs:
        info = pair.get("info") or {}
        result: dict[str, str] = {}
        for item in info.get("websites") or []:
            link = item.get("url")
            if isinstance(link, str) and link.startswith(URL_PREFIXES):
                result["Website"] = link
                break
        for item in info.get("socials") or []:
            kind = (item.get("type") or "").casefold()
            link = item.get("url")
            if not isinstance(link, str) or not link.startswith(URL_PREFIXES):
                continue
            if kind in ("twitter", "x"):
                result.setdefault("X/Twitter", link)
            elif kind == "telegram":
                result.setdefault("Telegram", link)
        if result:
            return result
    return {}


async def _get_json(client: httpx.AsyncClient, url: str):
    resp = await client.get(url, headers=HEADERS)
    resp.raise_for_status()
    return resp.json()


async def _shrine_chain(client: httpx.AsyncClient, ca: str) -> dict[str, str]:
    try:
        shrine = await _get_json(client, f"https://sol.shrine.trade/metadata?mint={ca}")
        result = extract_links(shrine)
        if result:
            log.info("Socials for %s via Shrine", ca)
            return result
        uri = shrine.get("uri") if isinstance(shrine, dict) else None
        if isinstance(uri, str) and uri.startswith(URL_PREFIXES):
            try:
                result = extract_links(await _get_json(client, uri))
                if result:
                    log.info("Socials for %s via launchpad URI", ca)
                    return result
            except Exception as exc:  # noqa: BLE001
                log.info("Launchpad URI unavailable for %s: %s", ca, exc)
    except Exception as exc:  # noqa: BLE001
        log.info("Shrine unavailable for %s: %s", ca, exc)
    return {}


async def _dexscreener(client: httpx.AsyncClient, ca: str) -> dict[str, str]:
    try:
        result = extract_dexscreener(
            await _get_json(client, f"https://api.dexscreener.com/latest/dex/tokens/{ca}"))
        if result:
            log.info("Socials for %s via DexScreener", ca)
            return result
    except Exception as exc:  # noqa: BLE001
        log.info("DexScreener unavailable for %s: %s", ca, exc)
    return {}


async def fetch_token_socials(client: httpx.AsyncClient, ca: str,
                              timeout: float | None = None) -> dict[str, str]:
    """Query Shrine/launchpad and DexScreener at the same time.

    Shrine's answer is preferred when it has links (same priority as before), but
    DexScreener is already in flight, so a slow or failing Shrine no longer adds
    its delay on top. `timeout` caps the whole lookup; on expiry the alert goes
    out without socials rather than late.
    """
    shrine = asyncio.ensure_future(_shrine_chain(client, ca))
    dex = asyncio.ensure_future(_dexscreener(client, ca))

    async def pick() -> dict[str, str]:
        return (await shrine) or (await dex)

    try:
        return await asyncio.wait_for(pick(), timeout)
    except asyncio.TimeoutError:
        log.warning("Socials lookup for %s timed out after %.1fs; sending without", ca, timeout)
        return {}
    finally:
        for task in (shrine, dex):
            task.cancel()
