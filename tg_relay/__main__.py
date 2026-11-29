"""Entry point.

    python -m tg_relay login   # one-time interactive Telegram login (creates the session file)
    python -m tg_relay check   # verify config, bot access and source channels, then exit
    python -m tg_relay run     # run the relay (default; what systemd starts)
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

import httpx
from telethon import TelegramClient, events

from . import __version__
from .botapi import BotApi
from .config import Config, ConfigError, load_config
from .relay import CALLERS, TRENCH, Relay

log = logging.getLogger("tg_relay")


def make_client(cfg: Config) -> TelegramClient:
    Path(cfg.session_path).parent.mkdir(parents=True, exist_ok=True)
    return TelegramClient(cfg.session_path, cfg.api_id, cfg.api_hash,
                          connection_retries=None, retry_delay=5, auto_reconnect=True)


def _secure_session(cfg: Config) -> None:
    session_file = Path(cfg.session_path + ".session")
    if session_file.exists():
        os.chmod(session_file, 0o600)


async def cmd_login(cfg: Config) -> int:
    client = make_client(cfg)
    await client.start(phone=cfg.phone)
    me = await client.get_me()
    print(f"Logged in as {me.first_name} (@{me.username}). Session saved to {cfg.session_path}.session")
    await client.disconnect()
    _secure_session(cfg)
    return 0


async def _authorized_client(cfg: Config) -> TelegramClient:
    client = make_client(cfg)
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise ConfigError("Telegram session is not logged in. Run: python -m tg_relay login")
    return client


async def _sources(client: TelegramClient, cfg: Config):
    sources = [(TRENCH, cfg.source_channel)]
    if cfg.second_source_channel:
        sources.append((CALLERS, cfg.second_source_channel))
    resolved = []
    for kind, name in sources:
        entity = await client.get_entity(name)
        resolved.append((kind, name, entity))
    return resolved


async def _check_bot(bot: BotApi, cfg: Config) -> str:
    me = await bot.get_me()
    member = await bot.call("getChatMember", {"chat_id": cfg.destination_chat_id,
                                              "user_id": me["id"]})
    status = member["result"]["status"]
    if status not in ("administrator", "creator", "member"):
        raise ConfigError(f"Bot @{me['username']} is '{status}' in the destination chat; "
                          "add it as an admin with permission to post.")
    return f"@{me['username']} ({status})"


async def cmd_check(cfg: Config) -> int:
    async with httpx.AsyncClient(timeout=20) as http:
        bot = BotApi(cfg.bot_token, http)
        print("Bot:", await _check_bot(bot, cfg))
    client = await _authorized_client(cfg)
    try:
        me = await client.get_me()
        print(f"User session: {me.first_name} (@{me.username})")
        for kind, name, entity in await _sources(client, cfg):
            print(f"Source [{kind}]: {name} -> {getattr(entity, 'title', entity.id)}")
    finally:
        await client.disconnect()
    print("All checks passed.")
    return 0


async def _heartbeat(relay: Relay, every: int = 3600) -> None:
    while True:
        await asyncio.sleep(every)
        log.info("Heartbeat: %s", relay.stats)


async def cmd_run(cfg: Config) -> int:
    client = await _authorized_client(cfg)
    _secure_session(cfg)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0),
                                 follow_redirects=True) as http:
        bot = BotApi(cfg.bot_token, http)
        relay = Relay(cfg, bot, http)
        bot_desc = await _check_bot(bot, cfg)

        async def download_photo(message):
            return await client.download_media(message, file=bytes)

        names = []
        for kind, name, entity in await _sources(client, cfg):
            async def handler(event, _kind=kind):
                try:
                    await relay.handle(event.message, _kind, download_photo)
                except Exception:  # noqa: BLE001 - never let one message kill the loop
                    log.exception("Unhandled error processing message")
            client.add_event_handler(handler, events.NewMessage(chats=entity))
            names.append(f"{name} [{kind}]")
            log.info("Monitoring %s (%s)", name, kind)

        log.info("tg_relay %s up. Bot %s -> chat %s. Dedup window: %d min",
                 __version__, bot_desc, cfg.destination_chat_id, cfg.dedup_minutes)
        await relay.notify_admin(f"✅ Relay {__version__} started. Watching: {', '.join(names)}",
                                 throttle=False)
        hb = asyncio.create_task(_heartbeat(relay))
        try:
            await client.run_until_disconnected()
        finally:
            hb.cancel()
            await relay.notify_admin("🛑 Relay disconnected; systemd will restart it.",
                                     throttle=False)
    # Returning non-zero makes systemd restart us.
    return 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else "run"
    commands = {"run": cmd_run, "login": cmd_login, "check": cmd_check}
    if command not in commands:
        print(__doc__)
        return 2
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(level=cfg.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # don't log URLs containing the bot token
    logging.getLogger("telethon").setLevel(logging.WARNING)
    try:
        return asyncio.run(commands[command](cfg))
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
