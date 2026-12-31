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


SERVER = "GEMINI_API_KEY=g\nTWILIO_AUTH_TOKEN=secret-token\nPUBLIC_HOST=https://x.ngrok.app/\nPHONE_HASH_KEY=hash-key\n"


def test_server_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TWILIO_AUTH_TOKEN", "PUBLIC_HOST", "DATABASE_PATH", "PHONE_HASH_KEY"):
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


def test_call_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("MAX_CONCURRENT_CALLS", "MAX_CALLS_PER_DAY"):
        monkeypatch.delenv(name, raising=False)
    settings = load_server_settings(env_file(tmp_path, SERVER))
    assert (settings.max_concurrent_calls, settings.max_calls_per_day) == (5, 100)
    text = SERVER + "MAX_CONCURRENT_CALLS=2\nMAX_CALLS_PER_DAY=7\n"
    settings = load_server_settings(env_file(tmp_path, text))
    assert (settings.max_concurrent_calls, settings.max_calls_per_day) == (2, 7)


@pytest.mark.parametrize("value", ["many", "-1", "2.5"])
def test_bad_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.delenv("MAX_CALLS_PER_DAY", raising=False)
    with pytest.raises(ConfigError, match="MAX_CALLS_PER_DAY"):
        load_server_settings(env_file(tmp_path, SERVER + f"MAX_CALLS_PER_DAY={value}\n"))


def test_hosting_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOST", "PORT", "TRUST_PROXY", "PHONE_NUMBER", "PHONE_HASH_KEY"):
        monkeypatch.delenv(name, raising=False)
    settings = load_server_settings(env_file(tmp_path, SERVER))
    assert (settings.host, settings.port, settings.trust_proxy) == ("127.0.0.1", 8000, False)
    assert settings.phone_number == "" and "hash-key" not in repr(settings)
    text = SERVER + "HOST=0.0.0.0\nPORT=9000\nTRUST_PROXY=1\nPHONE_NUMBER=+1 555\n"
    settings = load_server_settings(env_file(tmp_path, text))
    assert (settings.host, settings.port, settings.trust_proxy) == ("0.0.0.0", 9000, True)
    assert settings.phone_number == "+1 555"


def test_empty_hash_key_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHONE_HASH_KEY", raising=False)
    with pytest.raises(ConfigError, match="PHONE_HASH_KEY"):
        load_server_settings(env_file(tmp_path, SERVER.replace("PHONE_HASH_KEY=hash-key\n", "")))
