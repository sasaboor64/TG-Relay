import asyncio
from types import SimpleNamespace

import pytest
from telethon.tl.types import MessageEntityBold, MessageEntityTextUrl, MessageEntityUrl

from tg_relay import parsing
from tg_relay.botapi import BotApiError
from tg_relay.relay import CALLERS, TRENCH, Dedup, Relay, compose

CA = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"
CA2 = "So11111111111111111111111111111111111111112"


def cfg(**kw):
    base = dict(destination_chat_id=-100, trade_button_text="Trade on Cove",
                trade_url_template="https://t.me/cove_trading_bot?start=ref_safehands777-{ca}",
                dedup_minutes=30, admin_chat_id=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_ca_prefers_soulterminal_link():
    text = f"New Trending {CA2} chart"
    ents = [MessageEntityTextUrl(0, 3, f"https://soulterminal.ai/token/{CA}")]
    assert parsing.extract_ca(text, ents) == CA


def test_ca_falls_back_to_text():
    assert parsing.extract_ca(f"New Trending\n{CA}", []) == CA


def test_url_entity_after_emoji_uses_utf16_offsets():
    url = f"https://solscan.io/token/{CA}"
    text = f"🔥🔥 New Trending {url}"
    offset = parsing.utf16_len(text[: text.index("https")])
    ents = [MessageEntityUrl(offset, parsing.utf16_len(url))]
    assert parsing.entity_urls(text, ents) == [url]


def test_source_links_skips_trading_bot_deeplinks():
    text = "x"
    ents = [
        MessageEntityTextUrl(0, 1, "https://t.me/cove_trading_bot?start=abc"),
        MessageEntityTextUrl(0, 1, "https://dexscreener.com/solana/abc"),
        MessageEntityTextUrl(0, 1, "https://x.com/project"),
        MessageEntityTextUrl(0, 1, "https://t.me/projectchat"),
        MessageEntityTextUrl(0, 1, "https://project.io"),
        MessageEntityTextUrl(0, 1, "https://x.com/second"),
    ]
    assert parsing.source_links(text, ents) == [
        ("X/Twitter", "https://x.com/project"),
        ("Telegram", "https://t.me/projectchat"),
        ("Website", "https://project.io"),
    ]


def test_ca_code_entity_utf16_offset():
    text = f"🚀 CA: {CA}"
    ents = parsing.add_ca_code_entity(text, [], CA)
    assert ents == [{"type": "code", "offset": 7, "length": 44}]
    assert parsing.utf16_slice(text, 7, 44) == CA


def test_ca_code_entity_skipped_when_inside_link():
    text = f"CA {CA}"
    existing = [{"type": "text_link", "offset": 3, "length": 44, "url": "https://x"}]
    assert parsing.add_ca_code_entity(text, existing, CA) == existing


def test_ca_code_entity_nests_inside_bold():
    text = f"CA {CA}"
    ents = parsing.add_ca_code_entity(text, [{"type": "bold", "offset": 0, "length": 47}], CA)
    assert [e["type"] for e in ents] == ["bold", "code"]


def test_fit_to_limit_drops_overflow_entities():
    text = "a" * 10
    out, ents = parsing.fit_to_limit(text, [{"type": "bold", "offset": 0, "length": 3},
                                            {"type": "bold", "offset": 7, "length": 3}], 8)
    assert out == "a" * 7 + "…"
    assert ents == [{"type": "bold", "offset": 0, "length": 3}]


def test_dedup_window():
    d = Dedup(60)
    assert d.check_and_mark("a", now=0)
    assert not d.check_and_mark("a", now=30)
    assert d.check_and_mark("a", now=100)
    assert Dedup(0).check_and_mark("a") and Dedup(0).check_and_mark("a")


def test_compose_trench_filters_and_builds():
    out = asyncio.run(compose("hello", [], TRENCH, cfg(), None))
    assert out is None
    text = f"New Trending: $TKN\n{CA}"
    out = asyncio.run(compose(text, [MessageEntityBold(0, 12)], TRENCH, cfg(), None))
    assert out.ca == CA
    assert out.reply_markup["inline_keyboard"][0][0]["url"].endswith(f"ref_safehands777-{CA}")
    assert {"type": "bold", "offset": 0, "length": 12} in out.entities
    assert any(e["type"] == "code" for e in out.entities)


def test_compose_callers_uses_socials(monkeypatch):
    async def fake(http, ca, timeout=None):
        return {"Website": "https://tkn.io"}
    monkeypatch.setattr("tg_relay.relay.fetch_token_socials", fake)
    out = asyncio.run(compose(f"Call!\nCA: {CA}", [], CALLERS, cfg(), None))
    assert out.text.endswith("Website: https://tkn.io")


class FakeBot:
    def __init__(self, fail_entities=False):
        self.calls = []
        self.fail_entities = fail_entities

    async def call(self, method, fields, photo=None):
        self.calls.append((method, dict(fields), photo))
        if self.fail_entities and ("entities" in fields or "caption_entities" in fields):
            raise BotApiError(method, {"error_code": 400,
                                       "description": "Bad Request: can't parse entities"})
        return {"ok": True}


def msg(text, photo=False):
    return SimpleNamespace(id=1, message=text, entities=[], media=None,
                           photo=object() if photo else None)


async def _photo(_m):
    return b"img"


def test_relay_sends_photo_and_dedups():
    bot = FakeBot()
    r = Relay(cfg(), bot, None)
    asyncio.run(r.handle(msg(f"New Trending {CA}", photo=True), TRENCH, _photo))
    asyncio.run(r.handle(msg(f"New Trending {CA}", photo=True), TRENCH, _photo))
    assert len(bot.calls) == 1
    method, fields, photo = bot.calls[0]
    assert method == "sendPhoto" and photo == b"img" and "caption" in fields
    assert r.stats["duplicates"] == 1


def test_relay_long_caption_falls_back_to_text():
    bot = FakeBot()
    r = Relay(cfg(), bot, None)
    asyncio.run(r.handle(msg(f"New Trending {CA} " + "x" * 1100, photo=True), TRENCH, _photo))
    assert bot.calls[0][0] == "sendMessage"


def test_relay_retries_without_entities():
    bot = FakeBot(fail_entities=True)
    r = Relay(cfg(), bot, None)
    asyncio.run(r.handle(msg(f"New Trending {CA}"), TRENCH, _photo))
    assert len(bot.calls) == 2 and "entities" not in bot.calls[1][1]
    assert r.stats["relayed"] == 1


def test_socials_run_concurrently_and_prefer_shrine(monkeypatch):
    import time as _t
    from tg_relay import socials

    async def slow_shrine(client, ca):
        await asyncio.sleep(0.3)
        return {"Website": "https://shrine.example"}

    async def fast_dex(client, ca):
        await asyncio.sleep(0.3)
        return {"Website": "https://dex.example"}

    monkeypatch.setattr(socials, "_shrine_chain", slow_shrine)
    monkeypatch.setattr(socials, "_dexscreener", fast_dex)
    t0 = _t.monotonic()
    result = asyncio.run(socials.fetch_token_socials(None, CA, 2.0))
    assert result == {"Website": "https://shrine.example"}
    assert _t.monotonic() - t0 < 0.55  # ~0.3s in parallel, not 0.6s in series


def test_socials_fall_back_to_dex_when_shrine_empty(monkeypatch):
    from tg_relay import socials

    async def empty(client, ca):
        return {}

    async def dex(client, ca):
        return {"X/Twitter": "https://x.com/t"}

    monkeypatch.setattr(socials, "_shrine_chain", empty)
    monkeypatch.setattr(socials, "_dexscreener", dex)
    assert asyncio.run(socials.fetch_token_socials(None, CA, 2.0)) == {"X/Twitter": "https://x.com/t"}


def test_socials_timeout_returns_empty(monkeypatch):
    from tg_relay import socials

    async def hang(client, ca):
        await asyncio.sleep(10)
        return {"Website": "https://late.example"}

    monkeypatch.setattr(socials, "_shrine_chain", hang)
    monkeypatch.setattr(socials, "_dexscreener", hang)
    assert asyncio.run(socials.fetch_token_socials(None, CA, 0.1)) == {}


def test_handle_cancels_photo_download_when_skipped():
    finished = []

    async def download(message):
        await asyncio.sleep(5)
        finished.append(True)

    async def run():
        relay = Relay(cfg(socials_timeout=1), None, None)
        msg = SimpleNamespace(message="New Trending", id=1, media=None, entities=[], photo=object(),
                              date=None)  # no CA -> skipped after the download was queued
        await relay.handle(msg, TRENCH, download)
        await asyncio.sleep(0)
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]

    assert asyncio.run(run()) == []  # no download left running
    assert finished == []
