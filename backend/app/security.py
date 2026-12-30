from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

ALLOWED_MARKETPLACE_HOSTS: set[str] = {
    "www.vividseats.com",
    "vividseats.com",
    "www.tickpick.com",
    "tickpick.com",
    "www.ticketsmarter.com",
    "ticketsmarter.com",
    "gametime.co",
    "www.gametime.co",
    "seatgeek.com",
    "www.seatgeek.com",
    "www.ticketmaster.com",
    "ticketmaster.com",
    "www.stubhub.com",
    "stubhub.com",
    "www.viagogo.com",
    "viagogo.com",
    "www.axs.com",
    "axs.com",
    "www.ticketnetwork.com",
    "ticketnetwork.com",
    "www.ticketcity.com",
    "ticketcity.com",
}

_SECRET_PATTERN = re.compile(
    r"(apikey|api_key|client_secret|access_token|authorization|bearer)[=:\s]+[A-Za-z0-9._\-+/=]+",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    if not text:
        return text
    return _SECRET_PATTERN.sub(r"\1=[REDACTED]", text)


def validate_marketplace_url(url: str | None) -> str | None:
    """Validate that an external purchase/event URL is safe HTTPS on an allowlisted host."""
    if not url or not isinstance(url, str):
        return None
    candidate = url.strip()
    try:
        parsed = urlparse(candidate)
    except Exception:
        return None
    if parsed.scheme != "https":
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    if host not in ALLOWED_MARKETPLACE_HOSTS:
        return None
    # Prevent IP literals or userinfo tricks
    if parsed.username or parsed.password:
        return None
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    return candidate


def strip_affiliate_query(url: str | None, remove_params: set[str] | None = None) -> str | None:
    """Remove third-party affiliate tracking parameters (e.g. ESPN's wsUser=717)."""
    if not url:
        return None
    from urllib.parse import parse_qsl, urlencode, urlunparse

    params_to_drop = remove_params or {"wsUser"}
    parsed = urlparse(url)
    kept = [(k, v) for k, v in parse_qsl(parsed.query) if k not in params_to_drop]
    clean = urlunparse(parsed._replace(query=urlencode(kept)))
    return validate_marketplace_url(clean)


def sanitize_query(raw: str, max_length: int = 160) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", raw or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:max_length]
