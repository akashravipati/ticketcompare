from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

import httpx

from ..config import settings
from ..db import LocalDatabase, get_db
from ..models import (
    AvailabilityStatus,
    CanonicalEvent,
    FreshnessStatus,
    MarketplaceCapabilities,
    MarketplaceEvent,
    MarketplaceSearchResult,
    MarketplaceStatus,
    PriceVerificationStatus,
    ProviderHealth,
    SearchProgressState,
    TicketListing,
)
from ..security import redact_secrets, validate_marketplace_url

logger = logging.getLogger(__name__)


class MarketplaceAdapter(ABC):
    """Base contract for every marketplace adapter (Section 11)."""

    def __init__(self, meta: dict[str, Any], db: LocalDatabase | None = None) -> None:
        self.meta = meta
        self.id: str = meta["id"]
        self.name: str = meta["name"]
        self.tier: int = int(meta.get("tier", 2))
        self.website_url: str = meta["websiteUrl"]
        self.docs_url: str | None = meta.get("docsUrl")
        self.auth_type: str = meta.get("authType", "none")
        self.env_vars: list[str] = list(meta.get("envVars") or [])
        self.fee_policy: str = meta.get("feePolicy", "")
        self.acquisition_method: str = meta.get("acquisitionMethod", "")
        self.default_status = MarketplaceStatus(meta.get("defaultStatus", "direct_link_only"))
        self.capabilities = MarketplaceCapabilities.model_validate(meta.get("capabilities") or {})
        self.db = db or get_db()
        self._sem = asyncio.Semaphore(2)
        self._last_req_ts = 0.0
        self._min_interval = 1.0 / max(0.2, settings.provider_rate_limit_per_sec)

    def is_configured(self) -> bool:
        """True if this adapter has all required credentials (or needs none)."""
        return True

    def get_capabilities(self) -> MarketplaceCapabilities:
        return self.capabilities

    def get_search_url(self, canonical: CanonicalEvent) -> str | None:
        q = quote_plus(canonical.name)
        templates: dict[str, str] = {
            "vividseats": f"https://www.vividseats.com/search?searchTerm={q}",
            "tickpick": f"https://www.tickpick.com/search?q={q}",
            "ticketsmarter": f"https://www.ticketsmarter.com/search?q={q}",
            "gametime": f"https://gametime.co/search?q={q}",
            "seatgeek": f"https://seatgeek.com/search?search={q}",
            "ticketmaster": f"https://www.ticketmaster.com/search?q={q}",
            "stubhub": f"https://www.stubhub.com/secure/search?q={q}",
            "viagogo": f"https://www.viagogo.com/secure/search?q={q}",
            "axs": f"https://www.axs.com/search?q={q}",
            "ticketnetwork": f"https://www.ticketnetwork.com/search?q={q}",
            "ticketcity": "https://www.ticketcity.com/",
        }
        raw = templates.get(self.id)
        return validate_marketplace_url(raw)

    def get_purchase_url(self, event_url: str | None, canonical: CanonicalEvent) -> tuple[str | None, str]:
        safe_event = validate_marketplace_url(event_url)
        if safe_event:
            return safe_event, "event"
        return self.get_search_url(canonical), "search"

    async def _rate_limited_get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        retries: int = 1,
    ) -> httpx.Response:
        req_headers = {
            "User-Agent": settings.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml,application/json",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if headers:
            req_headers.update(headers)
        t_out = timeout or settings.request_timeout_sec
        last_exc: Exception | None = None

        async with self._sem:
            for attempt in range(retries + 1):
                now = time.monotonic()
                wait = self._min_interval - (now - self._last_req_ts)
                if wait > 0:
                    await asyncio.sleep(wait)
                self._last_req_ts = time.monotonic()
                try:
                    async with httpx.AsyncClient(
                        timeout=httpx.Timeout(t_out),
                        follow_redirects=True,
                        headers=req_headers,
                    ) as client:
                        resp = await client.get(url, params=params)
                        if resp.status_code in (429, 502, 503, 504) and attempt < retries:
                            await asyncio.sleep(0.5 * (2 ** attempt))
                            continue
                        return resp
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    last_exc = exc
                    if attempt < retries:
                        await asyncio.sleep(0.4 * (2 ** attempt))
                        continue
            assert last_exc is not None
            raise last_exc

    def _base_result(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool,
        status: MarketplaceStatus,
        message: str,
    ) -> MarketplaceSearchResult:
        url, url_type = self.get_purchase_url(None, canonical)
        return MarketplaceSearchResult(
            marketplace=self.id,
            marketplace_name=self.name,
            tier=self.tier,
            canonical_event_id=canonical.id,
            requested_quantity=quantity,
            require_adjacent=require_adjacent,
            progress_state=SearchProgressState.COMPLETED,
            status=status,
            status_message=message,
            is_fallback_link_only=True,
            price_verification_status=PriceVerificationStatus.PRICE_UNAVAILABLE,
            availability_status=AvailabilityStatus.UNKNOWN,
            purchase_url=url,
            purchase_url_type=url_type,
            freshness=FreshnessStatus.UNAVAILABLE,
            capabilities=self.get_capabilities(),
        )

    @abstractmethod
    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        """Primary comparison call returning standardized MarketplaceSearchResult."""

    async def match_event(self, canonical: CanonicalEvent) -> MarketplaceEvent | None:
        return self.db.get_event_mapping(canonical.id, self.id, max_age_sec=settings.mapping_cache_ttl_sec)

    async def get_listings(self, canonical: CanonicalEvent, quantity: int = 1) -> list[TicketListing]:
        res = await self.search_event_price(canonical, quantity=quantity)
        return res.eligible_listings

    def get_health_status(self) -> ProviderHealth:
        h = self.db.get_provider_health(self.id)
        configured = self.is_configured()
        current_status = self.default_status
        if self.auth_type == "free_api_key" and configured:
            current_status = MarketplaceStatus.EVENT_STARTING_PRICES if self.capabilities.event_level_pricing else MarketplaceStatus.EVENT_DISCOVERY_ONLY
        elif self.auth_type == "partner_oauth" and configured:
            current_status = MarketplaceStatus.EVENT_STARTING_PRICES
        last_s = datetime.fromisoformat(h["last_success_at"]) if h["last_success_at"] else None
        last_e = datetime.fromisoformat(h["last_error_at"]) if h["last_error_at"] else None
        return ProviderHealth(
            id=self.id,
            name=self.name,
            tier=self.tier,
            enabled=True,
            auth_type=self.auth_type,
            configured=configured,
            required_env_vars=self.env_vars,
            default_status=self.default_status,
            current_status=current_status,
            capabilities=self.get_capabilities(),
            fee_policy=self.fee_policy,
            acquisition_method=self.acquisition_method,
            docs_url=self.docs_url,
            website_url=self.website_url,
            last_success_at=last_s,
            last_error_at=last_e,
            last_error=redact_secrets(h["last_error"]) if h["last_error"] else None,
            avg_latency_ms=h["avg_latency_ms"],
            request_count=h["request_count"],
            error_count=h["error_count"],
        )
