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


def load_settings(env_file: str = ".env") -> Settings:
    # utf-8-sig: Windows Notepad can add a byte order mark that would hide the first name.
    values = {**dotenv_values(env_file, encoding="utf-8-sig"), **os.environ}
    key = (values.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise ConfigError("GEMINI_API_KEY is missing. Put it in the .env file.")
    model = (values.get("GEMINI_MODEL") or "").strip() or DEFAULT_MODEL
    return Settings(gemini_api_key=key, gemini_model=model)
