"""Core relay logic: turn a source message into a destination post."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import httpx

from . import parsing
from .botapi import BotApi, BotApiError
from .config import Config
from .socials import fetch_token_socials

log = logging.getLogger(__name__)

TRENCH = "trench"
CALLERS = "callers"


@dataclass
class Outgoing:
    ca: str
    text: str
    entities: list[dict]
    reply_markup: dict


@dataclass
class Dedup:
    window_seconds: float
    _seen: dict[str, float] = field(default_factory=dict)

    def check_and_mark(self, key: str, now: float | None = None) -> bool:
        """True if `key` is new (and records it); False if seen within the window."""
        if self.window_seconds <= 0:
            return True
        now = time.monotonic() if now is None else now
        for k in [k for k, t in self._seen.items() if now - t > self.window_seconds]:
            del self._seen[k]
        if key in self._seen:
            return False
        self._seen[key] = now
        return True

    def forget(self, key: str) -> None:
        self._seen.pop(key, None)


def wants(text: str, kind: str) -> bool:
    """Cheap pre-filter (no network) so the photo download can start early."""
    if kind == TRENCH:
        return "new trending" in text.casefold()
    return parsing.extract_ca_field(text) is not None


async def compose(message_text: str, entities, kind: str, cfg: Config,
                  http: httpx.AsyncClient) -> Outgoing | None:
    text = message_text or ""
    if kind == TRENCH:
        if "new trending" not in text.casefold():
            log.info("Skip trench message: not a New Trending alert")
            return None
        ca = parsing.extract_ca(text, entities)
        if not ca:
            log.warning("Skip trench message: New Trending alert without a detectable CA; text=%r", text[:200])
            return None
        lines = [f"{label}: {url}" for label, url in parsing.source_links(text, entities)]
    else:
        ca = parsing.extract_ca_field(text)
        if not ca:
            log.info("Skip callers message: no 'CA:' field; text=%r", text[:200])
            return None
        socials = await fetch_token_socials(http, ca, getattr(cfg, "socials_timeout", 3.0) or None)
        lines = [f"{label}: {url}" for label, url in socials.items()]

    text = parsing.append_lines(text, lines)
    bot_entities = parsing.add_ca_code_entity(text, parsing.bot_entities(entities), ca)
    markup = {"inline_keyboard": [[{
        "text": cfg.trade_button_text,
        "url": parsing.build_trade_url(cfg.trade_url_template, ca),
    }]]}
    return Outgoing(ca=ca, text=text, entities=bot_entities, reply_markup=markup)


class Relay:
    def __init__(self, cfg: Config, bot: BotApi, http: httpx.AsyncClient):
        self.cfg = cfg
        self.bot = bot
        self.http = http
        self.dedup = Dedup(cfg.dedup_minutes * 60)
        self.stats = {"relayed": 0, "skipped": 0, "duplicates": 0, "failed": 0}
        self._last_admin_alert = 0.0

    async def notify_admin(self, text: str, throttle: bool = True) -> None:
        if not self.cfg.admin_chat_id:
            return
        now = time.monotonic()
        if throttle and now - self._last_admin_alert < 300:
            return
        self._last_admin_alert = now
        try:
            await self.bot.call("sendMessage", {"chat_id": self.cfg.admin_chat_id,
                                                "text": text[:4000],
                                                "disable_web_page_preview": True})
        except Exception:  # noqa: BLE001
            log.exception("Could not notify admin")

    async def handle(self, message, kind: str, download_photo) -> None:
        text = message.message or ""
        log.info("Incoming %s message id=%s media=%s start=%r", kind, message.id,
                 type(message.media).__name__ if message.media else None, text[:80])

        started = time.monotonic()
        # Start the photo download now so it runs while we look up socials.
        photo_task = (asyncio.ensure_future(download_photo(message))
                      if message.photo and wants(text, kind) else None)
        out = None
        try:
            out = await compose(text, message.entities or [], kind, self.cfg, self.http)
            if out is None:
                self.stats["skipped"] += 1
            elif not self.dedup.check_and_mark(out.ca):
                self.stats["duplicates"] += 1
                log.info("Skip duplicate CA %s (seen in last %d min)", out.ca,
                         self.cfg.dedup_minutes)
                out = None
        finally:
            if out is None and photo_task:
                photo_task.cancel()  # skipped, duplicate or error: don't keep downloading
        if out is None:
            return
        composed = time.monotonic()

        try:
            photo = await photo_task if photo_task else None
            await self.send(out, photo)
            self.stats["relayed"] += 1
            age = time.time() - message.date.timestamp() if getattr(message, "date", None) else None
            log.info("Relayed CA %s in %.2fs (compose %.2fs)%s", out.ca,
                     time.monotonic() - started, composed - started,
                     f", %.1fs after source post" % age if age is not None else "")
        except Exception as exc:  # noqa: BLE001
            self.dedup.forget(out.ca)  # allow a later retry of the same token
            self.stats["failed"] += 1
            log.exception("Failed to relay CA %s", out.ca)
            await self.notify_admin(f"⚠️ Relay failed for CA {out.ca}: {exc}")

    async def send(self, out: Outgoing, photo: bytes | None) -> None:
        base = {"chat_id": self.cfg.destination_chat_id, "reply_markup": out.reply_markup}

        use_photo = bool(photo) and parsing.utf16_len(out.text) <= parsing.CAPTION_LIMIT
        if photo and not use_photo:
            log.info("Caption too long for a photo; sending as text message instead")

        if use_photo:
            method, text_key, ent_key = "sendPhoto", "caption", "caption_entities"
            text, entities = out.text, out.entities
        else:
            method, text_key, ent_key = "sendMessage", "text", "entities"
            text, entities = parsing.fit_to_limit(out.text, out.entities, parsing.TEXT_LIMIT)
            base["link_preview_options"] = {"is_disabled": True}

        if not text and not use_photo:
            log.warning("Nothing to send for CA %s", out.ca)
            return

        fields = dict(base)
        if text:
            fields[text_key] = text
        if entities:
            fields[ent_key] = entities

        try:
            await self.bot.call(method, fields, photo=photo if use_photo else None)
        except BotApiError as exc:
            # Malformed/overlapping entities shouldn't cost us the alert: resend plain.
            if "entit" in exc.description.lower() and ent_key in fields:
                log.warning("Entity error (%s); resending without formatting", exc.description)
                fields.pop(ent_key)
                await self.bot.call(method, fields, photo=photo if use_photo else None)
            else:
                raise
