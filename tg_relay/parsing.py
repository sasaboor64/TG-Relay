"""Pure message-parsing helpers (no network, easy to unit test)."""

from __future__ import annotations

import re
from typing import Iterable, Sequence

from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl

# Base58 Solana address, 32-44 chars, not embedded inside a longer alphanumeric run.
CA_PATTERN = re.compile(r"(?<![A-Za-z0-9])([1-9A-HJ-NP-Za-km-z]{32,44})(?![A-Za-z0-9])")
CA_FIELD_PATTERN = re.compile(r"CA\s*[:：]\s*([1-9A-HJ-NP-Za-km-z]{32,44})", re.IGNORECASE)
SOULTERMINAL_PATTERN = re.compile(r"soulterminal\.ai/token/([1-9A-HJ-NP-Za-km-z]{32,44})")

TEXT_LIMIT = 4096
CAPTION_LIMIT = 1024

BOT_ENTITY_TYPES = {
    "MessageEntityBold": "bold",
    "MessageEntityItalic": "italic",
    "MessageEntityUnderline": "underline",
    "MessageEntityStrike": "strikethrough",
    "MessageEntitySpoiler": "spoiler",
    "MessageEntityCode": "code",
    "MessageEntityPre": "pre",
    "MessageEntityTextUrl": "text_link",
    "MessageEntityUrl": "url",
    "MessageEntityMention": "mention",
    "MessageEntityHashtag": "hashtag",
    "MessageEntityCashtag": "cashtag",
    "MessageEntityBotCommand": "bot_command",
    "MessageEntityEmail": "email",
    "MessageEntityPhone": "phone_number",
    "MessageEntityBlockquote": "blockquote",
    "MessageEntityCustomEmoji": "custom_emoji",
}

# Links that belong to trading apps / explorers rather than to the project itself.
NON_PROJECT_HOSTS = (
    "solscan.io/", "dexscreener.com/", "soulterminal.ai/", "gmgn.ai/", "axiom.trade/",
    "pump.fun/", "birdeye.so/", "solana.fm/", "jup.ag/", "photon-sol.tinyastro.io/",
    "bullx.io/", "rugcheck.xyz/", "cove_trading_bot", "soul_scanner_bot",
)


def utf16_len(text: str) -> int:
    """Telegram offsets/lengths are measured in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def utf16_slice(text: str, offset: int, length: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[offset * 2:(offset + length) * 2].decode("utf-16-le", errors="ignore")


def entity_urls(text: str, entities: Iterable) -> list[str]:
    urls = []
    for entity in entities or []:
        if isinstance(entity, MessageEntityTextUrl):
            urls.append(entity.url)
        elif isinstance(entity, MessageEntityUrl):
            # Fixed vs. the original: offsets are UTF-16, so slice in UTF-16 too.
            # Plain str slicing broke links that came after emoji.
            urls.append(utf16_slice(text, entity.offset, entity.length))
    return [u for u in urls if u]


def extract_ca(text: str, entities: Sequence) -> str | None:
    """Find the token CA, preferring token-specific links over visible text."""
    urls = entity_urls(text, entities)
    for url in urls:
        match = SOULTERMINAL_PATTERN.search(url)
        if match:
            return match.group(1)
    for url in urls:
        if "soul_scanner_bot" in url or "solscan.io/token/" in url:
            match = CA_PATTERN.search(url)
            if match:
                return match.group(1)
    match = CA_PATTERN.search(text or "")
    return match.group(1) if match else None


def extract_ca_field(text: str) -> str | None:
    match = CA_FIELD_PATTERN.search(text or "")
    return match.group(1) if match else None


def classify_link(url: str) -> str | None:
    low = url.casefold()
    if any(h in low for h in ("t.me/", "telegram.me/")):
        # Bot deep links (e.g. trading bots) are not the project's Telegram.
        if any(h in low for h in NON_PROJECT_HOSTS) or "?start=" in low:
            return None
        return "Telegram"
    if any(h in low for h in ("twitter.com/", "x.com/")):
        return "X/Twitter"
    if "instagram.com/" in low:
        return "Instagram"
    if any(h in low for h in ("discord.gg/", "discord.com/")):
        return "Discord"
    if any(h in low for h in NON_PROJECT_HOSTS):
        return None
    return "Website"


def source_links(text: str, entities: Sequence) -> list[tuple[str, str]]:
    """First project link per category already embedded in the source alert."""
    result: list[tuple[str, str]] = []
    labels: set[str] = set()
    for url in entity_urls(text, entities):
        if not url.startswith(("https://", "http://")):
            continue
        label = classify_link(url)
        if label and label not in labels:
            labels.add(label)
            result.append((label, url))
    return result


def bot_entities(entities: Sequence) -> list[dict]:
    """Convert Telethon formatting entities into Bot API entity dicts."""
    result = []
    for entity in entities or []:
        kind = BOT_ENTITY_TYPES.get(type(entity).__name__)
        if not kind:
            continue
        item = {"type": kind, "offset": entity.offset, "length": entity.length}
        if kind == "text_link":
            item["url"] = entity.url
        elif kind == "pre" and getattr(entity, "language", None):
            item["language"] = entity.language
        elif kind == "custom_emoji":
            item["custom_emoji_id"] = str(entity.document_id)
        result.append(item)
    return result


_NO_NEST_WITH_CODE = {"code", "pre", "url", "text_link", "mention", "hashtag",
                      "cashtag", "bot_command", "email", "phone_number", "custom_emoji"}


def add_ca_code_entity(text: str, entities: list[dict], ca: str) -> list[dict]:
    """Make the CA tap-to-copy (code) unless that would clash with an existing entity."""
    start = text.find(ca)
    if start < 0:
        return entities
    offset = utf16_len(text[:start])
    length = utf16_len(ca)
    for e in entities:
        overlaps = e["offset"] < offset + length and offset < e["offset"] + e["length"]
        if overlaps and e["type"] in _NO_NEST_WITH_CODE:
            return entities
    return sorted(entities + [{"type": "code", "offset": offset, "length": length}],
                  key=lambda e: (e["offset"], -e["length"]))


def append_lines(text: str, lines: Sequence[str]) -> str:
    if not lines:
        return text
    return text.rstrip() + "\n\n" + "\n".join(lines)


def fit_to_limit(text: str, entities: list[dict], limit: int) -> tuple[str, list[dict]]:
    """Truncate text to `limit` UTF-16 units, dropping entities that no longer fit."""
    if utf16_len(text) <= limit:
        return text, entities
    cut = limit - 1
    truncated = utf16_slice(text, 0, cut) + "…"
    kept = [e for e in entities if e["offset"] + e["length"] <= cut]
    return truncated, kept


def build_trade_url(template: str, ca: str) -> str:
    return template.replace("{ca}", ca)
