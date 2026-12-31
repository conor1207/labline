import pytest
from twilio.request_validator import RequestValidator

from labline.signature import matching_variant, signed_by_twilio

TOKEN = "test-token"
URL = "https://h.app/twiml"
PARAMS = {"CallSid": "CA1", "CallerCity": ""}


def sign(url: str = URL, params: dict[str, str] = PARAMS, token: str = TOKEN) -> str:
    return str(RequestValidator(token).compute_signature(url, params))


def test_good_signature() -> None:
    assert signed_by_twilio(TOKEN, URL, PARAMS, sign())


@pytest.mark.parametrize(
    "signature",
    [None, "", "nonsense", sign(token="other"), sign(url="https://evil.app/twiml"),
     sign(params={"CallSid": "CA2", "CallerCity": ""}), sign(params={"CallSid": "CA1"})],
)  # fmt: skip
def test_bad_signature(signature: str | None) -> None:
    assert not signed_by_twilio(TOKEN, URL, PARAMS, signature)


@pytest.mark.parametrize(
    ("signed", "name"),
    [
        ("wss://h.app/ws/", "trailing slash"),
        ("wss://h.app:443/ws", "port 443"),
        ("https://h.app/ws", "https instead of wss"),
        ("wss://other/ws", "none"),
    ],
)
def test_names_the_variant(signed: str, name: str) -> None:
    signature = sign(signed, {})
    assert matching_variant(TOKEN, "wss://h.app/ws", {}, signature) == name
    assert not signed_by_twilio(TOKEN, "wss://h.app/ws", {}, signature)
