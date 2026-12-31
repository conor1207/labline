"""Settings from environment variables and the .env file."""

import os
from dataclasses import dataclass, field

from dotenv import dotenv_values

DEFAULT_MODEL = "gemini-3.5-flash-lite"


class ConfigError(Exception):
    """A setting is missing."""


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(repr=False)  # so it can't be printed by accident
    gemini_model: str = DEFAULT_MODEL


@dataclass(frozen=True)
class ServerSettings(Settings):
    """What the phone server needs on top of Gemini."""

    twilio_auth_token: str = field(default="", repr=False)
    public_host: str = ""
    database_path: str = "labline.db"
    max_concurrent_calls: int = 5
    max_calls_per_day: int = 100
    phone_hash_key: str = field(default="", repr=False)
    phone_number: str = ""  # shown on the web page
    host: str = "127.0.0.1"
    port: int = 8000
    trust_proxy: bool = False  # only behind a proxy that sets X-Real-IP


def _read(env_file: str) -> dict[str, str]:
    # utf-8-sig: Windows Notepad can add a byte order mark that would hide the first name.
    values = {**dotenv_values(env_file, encoding="utf-8-sig"), **os.environ}
    return {name: (value or "").strip() for name, value in values.items()}


def _required(values: dict[str, str], name: str) -> str:
    if not values.get(name):
        raise ConfigError(f"{name} is missing. Put it in the .env file.")
    return values[name]


def _count(values: dict[str, str], name: str, default: int) -> int:
    text = values.get(name) or str(default)
    if not (text.isascii() and text.isdigit()):
        raise ConfigError(f"{name} has to be a whole number. Check the .env file.")
    return int(text)


def load_settings(env_file: str = ".env") -> Settings:
    values = _read(env_file)
    return Settings(
        gemini_api_key=_required(values, "GEMINI_API_KEY"),
        gemini_model=values.get("GEMINI_MODEL") or DEFAULT_MODEL,
    )


def load_server_settings(env_file: str = ".env") -> ServerSettings:
    values = _read(env_file)
    gemini = load_settings(env_file)
    host = _required(values, "PUBLIC_HOST").split("://")[-1].rstrip("/")
    return ServerSettings(
        gemini_api_key=gemini.gemini_api_key,
        gemini_model=gemini.gemini_model,
        twilio_auth_token=_required(values, "TWILIO_AUTH_TOKEN"),
        public_host=host,
        database_path=values.get("DATABASE_PATH") or "labline.db",
        max_concurrent_calls=_count(values, "MAX_CONCURRENT_CALLS", 5),
        max_calls_per_day=_count(values, "MAX_CALLS_PER_DAY", 100),
        phone_hash_key=_required(values, "PHONE_HASH_KEY"),
        phone_number=values.get("PHONE_NUMBER", ""),
        host=values.get("HOST") or "127.0.0.1",
        port=_count(values, "PORT", 8000),
        trust_proxy=values.get("TRUST_PROXY") == "1",
    )
