"""Checks that a request really came from Twilio."""

from collections.abc import Mapping

from twilio.request_validator import RequestValidator


def signed_by_twilio(
    token: str, url: str, params: Mapping[str, str], signature: str | None
) -> bool:
    if not signature:
        return False
    return bool(RequestValidator(token).validate(url, dict(params), signature))


def matching_variant(
    token: str, url: str, params: Mapping[str, str], signature: str | None
) -> str:
    """For the log when a check fails: which near-miss URL was signed, if any.

    It never changes the answer. It tells us what to fix after the first real call.
    """
    scheme, _, rest = url.partition("://")
    host, _, path = rest.partition("/")
    variants = {
        "trailing slash": f"{url}/",
        "port 443": f"{scheme}://{host}:443/{path}",
        "https instead of wss": f"https://{rest}",
    }
    for name, variant in variants.items():
        if variant != url and signed_by_twilio(token, variant, params, signature):
            return name
    return "none"
