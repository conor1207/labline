from pathlib import Path

import pytest

from labline.config import ConfigError, load_server_settings, load_settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)


def env_file(tmp_path: Path, text: str, encoding: str = "utf-8") -> str:
    path = tmp_path / ".env"
    path.write_text(text, encoding=encoding)
    return str(path)


def test_reads_env_file(tmp_path: Path) -> None:
    settings = load_settings(env_file(tmp_path, "GEMINI_API_KEY=abc123\nGEMINI_MODEL=m\n"))
    assert (settings.gemini_api_key, settings.gemini_model) == ("abc123", "m")


def test_notepad_byte_order_mark(tmp_path: Path) -> None:
    path = env_file(tmp_path, "GEMINI_API_KEY=abc123\n", encoding="utf-8-sig")
    assert load_settings(path).gemini_api_key == "abc123"


def test_default_model(tmp_path: Path) -> None:
    path = env_file(tmp_path, "GEMINI_API_KEY=abc123\nGEMINI_MODEL=\n")
    assert load_settings(path).gemini_model == "gemini-3.5-flash-lite"


def test_environment_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "from-environment")
    path = env_file(tmp_path, "GEMINI_API_KEY=from-file\n")
    assert load_settings(path).gemini_api_key == "from-environment"


@pytest.mark.parametrize("text", ["", "GEMINI_API_KEY=\n", "GEMINI_API_KEY=   \n"])
def test_missing_key(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match=r"GEMINI_API_KEY.*\.env"):
        load_settings(env_file(tmp_path, text))


def test_key_is_not_in_repr(tmp_path: Path) -> None:
    assert "abc123" not in repr(load_settings(env_file(tmp_path, "GEMINI_API_KEY=abc123\n")))


SERVER = "GEMINI_API_KEY=g\nTWILIO_AUTH_TOKEN=secret-token\nPUBLIC_HOST=https://x.ngrok.app/\n"


def test_server_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TWILIO_AUTH_TOKEN", "PUBLIC_HOST", "DATABASE_PATH"):
        monkeypatch.delenv(name, raising=False)
    settings = load_server_settings(env_file(tmp_path, SERVER))
    assert settings.public_host == "x.ngrok.app"
    assert settings.twilio_auth_token == "secret-token"
    assert settings.database_path == "labline.db"
    assert "secret-token" not in repr(settings)


@pytest.mark.parametrize("name", ["TWILIO_AUTH_TOKEN", "PUBLIC_HOST"])
def test_missing_server_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("PUBLIC_HOST", raising=False)
    text = "".join(line + "\n" for line in SERVER.splitlines() if not line.startswith(name))
    with pytest.raises(ConfigError, match=name):
        load_server_settings(env_file(tmp_path, text))
