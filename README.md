# TG-Relay: Telegram Token Alert Relay (v2)

This relay reads token alerts from Telegram source channels with a **user session** (Telethon). It then reposts them to your destination chat through a **bot**, adding a tap-to-copy CA and a trade button.

This version rebuilds the recovered `relay_final.py` (Oct 2026). It keeps the same behaviour, plus the fixes and improvements listed below.

## What it does

| Source | Filter | Enrichment |
|---|---|---|
| `SOURCE_CHANNEL` (default `soltrenchtrending`) | only posts containing **New Trending** | project links already in the post (Website / X / Telegram / Discord / Instagram) |
| `SECOND_SOURCE_CHANNEL` (default `MooDengPresidentCallers`) | posts with a `CA: <address>` field | socials looked up via Shrine → launchpad metadata URI → DexScreener |

Every relayed post keeps its formatting and photo. The CA is set as `code` so it can be tapped to copy. Each post gets an inline **Trade on Cove** button (`TRADE_URL_TEMPLATE`).

## What changed vs. `relay_final.py`

**Bug fixes**
- URL entities after emoji were cut out at the wrong place, because Telegram offsets are counted in UTF-16 and the old code used plain Python string indexing. Links after emoji now extract correctly.
- `t.me/cove_trading_bot?start=…` and other bot deep links were labelled as the project's "Telegram". They are now excluded.
- Captions over 1024 characters made `sendPhoto` fail, so the alert was lost. The relay now falls back to a text message, and long text is trimmed to fit 4096 characters.
- A CA inside an existing link or code entity got an overlapping `code` entity, which the Bot API rejects. Overlaps are now avoided. If entity parsing still fails, the post is resent without formatting instead of being dropped.

**Reliability**
- All HTTP calls are now async (`httpx`). Before, blocking `urllib` calls (up to 3 × 4 s social lookups) froze the whole Telethon event loop.
- Bot API retries back off and follow `retry_after` on HTTP 429 and 5xx errors.
- **Dedup:** the same CA is not reposted within `DEDUP_MINUTES` (default 30; set 0 to disable).
- The relay runs under systemd with automatic restart and hardening. Bad config or a missing login exits with code 2, so systemd doesn't restart-loop against Telegram.
- Login is a separate step (`relayctl login`), so the service never hangs waiting for a login code.
- `relayctl check` confirms that the bot is an admin in the destination chat and that both sources resolve.
- An hourly heartbeat writes stats to the log. Optional `ADMIN_CHAT_ID` sends you start, stop and failure notices.

**Configuration**
- Everything is set in `.env`. There are no hard-coded paths or channels. The second source, button text and referral URL are all configurable.
- `httpx` logging is silenced so the bot token never appears in logs. `.env` and the session file are `chmod 600`.

## Deploy to a new AWS Lightsail server

Requires the AWS CLI v2 on your machine, logged in to your AWS account.

```bash
git clone <this repo> && cd TG-Relay
bash deploy/lightsail-create.sh tg-relay us-east-1 nano_3_0   # creates server, static IP, SSH-only firewall, daily snapshots
bash deploy/push.sh ubuntu@<IP> ~/.ssh/tg-relay-key.pem       # uploads code, installs everything
```

<details><summary>Prefer the Lightsail console?</summary>

Create an **Ubuntu 24.04** instance (the $5 plan is enough), attach a static IP and open only port 22. Then from your machine run `bash deploy/push.sh ubuntu@<IP> <your-key.pem>`. Or copy the repo onto the server and run `sudo bash deploy/bootstrap.sh`.
</details>

Then, on the server (`ssh -i ~/.ssh/tg-relay-key.pem ubuntu@<IP>`):

```bash
sudo relayctl edit     # fill in TG_API_ID, TG_API_HASH, TG_PHONE, BOT_TOKEN, DESTINATION_GROUP_ID
sudo relayctl login    # enter the Telegram login code (and 2FA password)
sudo relayctl check    # verifies bot + sources
sudo relayctl start
sudo relayctl logs     # follow live logs
```

**Moving from the old server:** you can copy the old `/home/ubuntu/token-relay/.env` values. A new login is the cleanest choice for the session. If you want to reuse the old `relay_session.session` instead, copy it to `/opt/tg-relay/data/relay_session.session` (owner `tgrelay`, mode 600). **Stop the old server first.** Two machines using one session at the same time can get it revoked.

**Updates:** run `bash deploy/push.sh ubuntu@<IP> <key>` again. It re-installs and restarts the service, and keeps `.env` and the session.

### Server layout

```
/opt/tg-relay/            code + venv (user tgrelay)
/opt/tg-relay/.env        credentials (600)
/opt/tg-relay/data/       Telethon session (700)
/etc/systemd/system/tg-relay.service
/usr/local/bin/relayctl   edit | login | check | start | stop | restart | status | logs
```

## Local development

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
cp .env.example .env   # then: python -m tg_relay login / check / run
```

## Security notes

- Never commit `.env` or `*.session` files (they are in `.gitignore`). A session file gives full access to the Telegram account.
- Token alerts are untrusted third-party content. This relay forwards them and does not judge whether a token is safe.
