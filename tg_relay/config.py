"""Configuration loaded from environment / .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent

DEFAULT_TRADE_URL = "https://t.me/cove_trading_bot?start=ref_safehands777-{ca}"


class ConfigError(RuntimeError):
    pass


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("your_"):
        raise ConfigError(f"Missing required setting {name} (set it in .env)")
    return value


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    phone: str
    bot_token: str
    destination_chat_id: int
    source_channel: str
    second_source_channel: str  # empty string disables the second source
    session_path: str
    trade_url_template: str
    trade_button_text: str
    dedup_minutes: int
    socials_timeout: float
    admin_chat_id: int | None
    log_level: str


def load_config() -> Config:
    env_file = os.environ.get("RELAY_ENV_FILE") or str(PROJECT_DIR / ".env")
    load_dotenv(env_file)

    try:
        api_id = int(_required("TG_API_ID"))
    except ValueError as exc:
        raise ConfigError("TG_API_ID must be numeric") from exc

    try:
        destination = int(_required("DESTINATION_GROUP_ID"))
    except ValueError as exc:
        raise ConfigError("DESTINATION_GROUP_ID must be a numeric chat id") from exc

    template = os.environ.get("TRADE_URL_TEMPLATE", "").strip() or DEFAULT_TRADE_URL
    if "{ca}" not in template:
        raise ConfigError("TRADE_URL_TEMPLATE must contain the placeholder {ca}")

    admin_raw = os.environ.get("ADMIN_CHAT_ID", "").strip()

    return Config(
        api_id=api_id,
        api_hash=_required("TG_API_HASH"),
        phone=_required("TG_PHONE"),
        bot_token=_required("BOT_TOKEN"),
        destination_chat_id=destination,
        source_channel=os.environ.get("SOURCE_CHANNEL", "").strip() or "soltrenchtrending",
        second_source_channel=os.environ.get(
            "SECOND_SOURCE_CHANNEL", "MooDengPresidentCallers"
        ).strip(),
        session_path=os.environ.get("RELAY_SESSION", "").strip()
        or str(PROJECT_DIR / "data" / "relay_session"),
        trade_url_template=template,
        trade_button_text=os.environ.get("TRADE_BUTTON_TEXT", "").strip() or "Trade on Cove",
        dedup_minutes=_int("DEDUP_MINUTES", 30),
        socials_timeout=_float("SOCIALS_TIMEOUT", 3.0),
        admin_chat_id=int(admin_raw) if admin_raw else None,
        log_level=os.environ.get("LOG_LEVEL", "INFO").strip().upper() or "INFO",
    )
