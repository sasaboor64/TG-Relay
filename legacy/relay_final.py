# -*- coding: utf-8 -*-



import os

import re

import json

import logging

import urllib.request

import urllib.error

import uuid

from dotenv import load_dotenv

from telethon import TelegramClient, events

from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl



load_dotenv("/home/ubuntu/token-relay/.env")



API_ID = int(os.environ["TG_API_ID"])

API_HASH = os.environ["TG_API_HASH"]

PHONE = os.environ["TG_PHONE"]

BOT_TOKEN = os.environ["BOT_TOKEN"]

SOURCE_CHANNEL = os.getenv("SOURCE_CHANNEL", "soltrenchtrending")
SECOND_SOURCE_CHANNEL = "MooDengPresidentCallers"

DESTINATION_GROUP_ID = int(os.environ["DESTINATION_GROUP_ID"])



client = TelegramClient(

    "/home/ubuntu/token-relay/relay_session",

    API_ID,

    API_HASH,

)



logging.basicConfig(

    level=logging.INFO,

    format="%(asctime)s %(levelname)s: %(message)s",

)



CA_PATTERN = re.compile(r"(?<![A-Za-z0-9])([1-9A-HJ-NP-Za-km-z]{32,44})(?![A-Za-z0-9])")





def extract_ca(message):

    # Prefer known token-specific links over arbitrary text.

    entities = message.entities or []



    for entity in entities:

        url = None



        if isinstance(entity, MessageEntityTextUrl):

            url = entity.url

        elif isinstance(entity, MessageEntityUrl):

            text = message.message or ""

            url = text[entity.offset:entity.offset + entity.length]



        if not url:

            continue



        match = re.search(r"soulterminal\.ai/token/([1-9A-HJ-NP-Za-km-z]{32,44})", url)

        if match:

            return match.group(1)



    # Other token-specific links as fallback.

    for entity in entities:

        url = None



        if isinstance(entity, MessageEntityTextUrl):

            url = entity.url

        elif isinstance(entity, MessageEntityUrl):

            text = message.message or ""

            url = text[entity.offset:entity.offset + entity.length]



        if not url:

            continue



        if "soul_scanner_bot" in url or "solscan.io/token/" in url:

            match = CA_PATTERN.search(url)

            if match:

                return match.group(1)



    # Last resort: look for a CA in the visible message text.

    text = message.message or ""

    match = CA_PATTERN.search(text)

    return match.group(1) if match else None





def bot_entities(message):

    """Convert supported Telegram formatting entities for the Bot API."""

    result = []

    supported = {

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

    }



    for entity in message.entities or []:

        entity_type = supported.get(type(entity).__name__)

        if not entity_type:

            continue



        item = {

            "type": entity_type,

            "offset": entity.offset,

            "length": entity.length,

        }



        if entity_type == "text_link":

            item["url"] = entity.url

        elif entity_type == "pre" and getattr(entity, "language", None):

            item["language"] = entity.language



        result.append(item)



    return result





def bot_api_request(method, fields, file_bytes=None, filename="alert.jpg"):

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"



    if file_bytes is None:

        data = json.dumps(fields).encode("utf-8")

        request = urllib.request.Request(

            url,

            data=data,

            headers={"Content-Type": "application/json"},

            method="POST",

        )

    else:

        boundary = "----Relay" + uuid.uuid4().hex

        chunks = []



        for key, value in fields.items():

            chunks.extend([

                f"--{boundary}\r\n".encode(),

                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),

                (json.dumps(value) if isinstance(value, (dict, list)) else str(value)).encode(),

                b"\r\n",

            ])



        chunks.extend([

            f"--{boundary}\r\n".encode(),

            f'Content-Disposition: form-data; name="photo"; filename="{filename}"\r\n'.encode(),

            b"Content-Type: application/octet-stream\r\n\r\n",

            file_bytes,

            b"\r\n",

            f"--{boundary}--\r\n".encode(),

        ])



        request = urllib.request.Request(

            url,

            data=b"".join(chunks),

            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},

            method="POST",

        )



    with urllib.request.urlopen(request, timeout=30) as response:

        result = json.load(response)



    if not result.get("ok"):

        raise RuntimeError(f"Telegram API error: {result}")



    return result




def fetch_token_socials(ca):
    """Find token socials from Shrine/launchpad metadata, then DexScreener."""
    headers = {"User-Agent": "token-relay/1.0", "Accept": "application/json"}
    url_prefixes = ("https://", "http://")

    def extract_links(data):
        """Read common social fields from one or more metadata dictionaries."""
        if not isinstance(data, dict):
            return {}
        sources = [data]
        for key in ("metadata", "socials", "links", "data", "extensions"):
            value = data.get(key)
            if isinstance(value, dict):
                sources.append(value)
        aliases = {
            "Website": ("website", "website_url", "external_url", "homepage"),
            "X/Twitter": ("twitter", "x", "twitter_url", "x_url"),
            "Telegram": ("telegram", "telegram_url", "telegram_group"),
        }
        result = {}
        for label, keys in aliases.items():
            for source in sources:
                for key in keys:
                    value = source.get(key)
                    if isinstance(value, str) and value.startswith(url_prefixes):
                        result[label] = value
                        break
                if label in result:
                    break
        return result

    shrine_data = None
    try:
        request = urllib.request.Request(
            f"https://sol.shrine.trade/metadata?mint={ca}", headers=headers
        )
        with urllib.request.urlopen(request, timeout=4) as response:
            shrine_data = json.load(response)
        result = extract_links(shrine_data)
        if result:
            logging.info("Social metadata found via Shrine for %s", ca)
            return result

        # Shrine exposes the original launchpad metadata URI. Fetch it directly
        # when its background social-metadata fetch is not ready or has no links.
        metadata_uri = shrine_data.get("uri") if isinstance(shrine_data, dict) else None
        if isinstance(metadata_uri, str) and metadata_uri.startswith(url_prefixes):
            try:
                request = urllib.request.Request(metadata_uri, headers=headers)
                with urllib.request.urlopen(request, timeout=4) as response:
                    launchpad_metadata = json.load(response)
                result = extract_links(launchpad_metadata)
                if result:
                    logging.info("Social metadata found in launchpad URI for %s", ca)
                    return result
            except Exception as exc:
                logging.info("Launchpad metadata URI unavailable for %s: %s", ca, exc)

        if isinstance(shrine_data, dict):
            logging.info(
                "Shrine returned no socials for %s (launchpad=%r, metadata_fetched=%r)",
                ca, shrine_data.get("launchpad"), shrine_data.get("metadata_fetched")
            )
    except Exception as exc:
        logging.info("Shrine metadata unavailable for %s: %s", ca, exc)

    try:
        request = urllib.request.Request(
            f"https://api.dexscreener.com/latest/dex/tokens/{ca}", headers=headers
        )
        with urllib.request.urlopen(request, timeout=4) as response:
            data = json.load(response)
        pairs = (data.get("pairs") or []) if isinstance(data, dict) else []
        for pair in pairs:
            info = pair.get("info") or {}
            result = {}
            for item in info.get("websites") or []:
                link = item.get("url")
                if isinstance(link, str) and link.startswith(url_prefixes):
                    result["Website"] = link
                    break
            for item in info.get("socials") or []:
                kind = (item.get("type") or "").casefold()
                link = item.get("url")
                if not isinstance(link, str) or not link.startswith(url_prefixes):
                    continue
                if kind in ("twitter", "x") and "X/Twitter" not in result:
                    result["X/Twitter"] = link
                elif kind == "telegram" and "Telegram" not in result:
                    result["Telegram"] = link
            if result:
                logging.info("Social metadata found via DexScreener for %s", ca)
                return result
    except Exception as exc:
        logging.info("DexScreener metadata unavailable for %s: %s", ca, exc)
    return {}


def source_links(message):
    """Expose social URLs already embedded in the primary source alert."""
    text = message.message or ""
    found = []
    seen = set()
    for entity in message.entities or []:
        url = None
        if isinstance(entity, MessageEntityTextUrl):
            url = entity.url
        elif isinstance(entity, MessageEntityUrl):
            url = text[entity.offset:entity.offset + entity.length]
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            continue
        low = url.casefold()
        if any(host in low for host in ("t.me/", "telegram.me/")):
            label = "Telegram"
        elif any(host in low for host in ("twitter.com/", "x.com/")):
            label = "X/Twitter"
        elif any(host in low for host in ("instagram.com/",)):
            label = "Instagram"
        elif any(host in low for host in ("discord.gg/", "discord.com/")):
            label = "Discord"
        else:
            # Avoid app/trading/referral links; retain actual project websites only.
            if any(host in low for host in (
                "solscan.io/", "dexscreener.com/", "soulterminal.ai/",
                "gmgn.ai/", "axiom.trade/", "pump.fun/", "birdeye.so/",
                "solana.fm/", "jup.ag/", "cove_trading_bot", "soul_scanner_bot",
            )):
                continue
            label = "Website"
        if url not in seen:
            seen.add(url)
            found.append((label, url))
    # Keep the first link per category, preserving source order.
    result = []
    labels = set()
    for label, url in found:
        if label not in labels:
            labels.add(label)
            result.append((label, url))
    return result


async def handle_alert(event, source_kind="trench"):

    message = event.message

    text = message.message or ""



    logging.info(

        "Incoming message ID=%s, text_start=%r, media=%s",

        message.id,

        text[:100],

        type(message.media).__name__ if message.media else "None",

    )



    if source_kind == "trench":
        if "new trending" not in text.casefold():
            logging.info("Skipping message ID=%s: not a New Trending alert", message.id)
            return
        ca = extract_ca(message)
        if not ca:
            logging.warning("New Trending alert found, but no CA was extracted.")
            return
        links = source_links(message)
        if links:
            link_lines = [f"{label}: {url}" for label, url in links]
            text = text.rstrip() + "\n\n" + "\n".join(link_lines)
    else:
        match = re.search(
            r"CA\s*[:：]\s*([1-9A-HJ-NP-Za-km-z]{32,44})",
            text,
            re.IGNORECASE,
        )
        if not match:
            logging.warning(
                "Skipping MooDeng message ID=%s: CA field not matched; text=%r",
                message.id,
                text[:500],
            )
            return
        ca = match.group(1)
        socials = fetch_token_socials(ca)
        if socials:
            social_lines = [f"{label}: {url}" for label, url in socials.items()]
            text = text.rstrip() + "\n\n" + "\n".join(social_lines)
        else:
            logging.info("No social metadata found for CA %s", ca)

    trade_url = (

        "https://t.me/cove_trading_bot"

        f"?start=ref_safehands777-{ca}"

    )



    fields = {

        "chat_id": DESTINATION_GROUP_ID,

        "reply_markup": {

            "inline_keyboard": [[

                {"text": "Trade on Cove", "url": trade_url}

            ]]

        },

    }



    entities = bot_entities(message)
    ca_start = text.find(ca)
    if ca_start >= 0:
        offset = len(text[:ca_start].encode("utf-16-le")) // 2
        length = len(ca.encode("utf-16-le")) // 2
        entities.append({"type": "code", "offset": offset, "length": length})
        entities.sort(key=lambda item: item["offset"])



    if text:

        fields["caption" if message.photo else "text"] = text

        if entities:

            fields["caption_entities" if message.photo else "entities"] = entities



    try:

        if message.photo:

            photo_bytes = await client.download_media(message, file=bytes)

            if photo_bytes:

                bot_api_request(

                    "sendPhoto",

                    fields,

                    file_bytes=photo_bytes,

                )

            else:

                bot_api_request("sendMessage", fields)

        elif text:

            bot_api_request("sendMessage", fields)

        else:

            logging.warning("Skipping alert with no text.")

            return






        logging.info("Relayed alert with embedded CA: %s", ca)



    except Exception:

        logging.exception("Failed to relay alert. CA: %s", ca)





async def handle_trench_alert(event):
    await handle_alert(event, source_kind="trench")


async def handle_moodeng_alert(event):
    await handle_alert(event, source_kind="moodeng")


async def main():
    await client.start(phone=PHONE)
    source = await client.get_entity(SOURCE_CHANNEL)
    second_source = await client.get_entity(SECOND_SOURCE_CHANNEL)

    logging.info("Monitoring source: %s", SOURCE_CHANNEL)
    logging.info("Monitoring second source: %s", SECOND_SOURCE_CHANNEL)
    logging.info("Destination group ID: %s", DESTINATION_GROUP_ID)
    logging.info("Filter: New Trending only for primary source; CA field for second source")

    client.add_event_handler(
        handle_trench_alert,
        events.NewMessage(chats=source),
    )
    client.add_event_handler(
        handle_moodeng_alert,
        events.NewMessage(chats=second_source),
    )

    await client.run_until_disconnected()


if __name__ == "__main__":

    import asyncio

    asyncio.run(main())

