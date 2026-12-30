from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

import httpx

from ..config import settings
from ..models import (
    AvailabilityStatus,
    CanonicalEvent,
    FeeInclusionStatus,
    FreshnessStatus,
    MarketplaceEvent,
    MarketplaceSearchResult,
    MarketplaceStatus,
    PriceSummary,
    PriceVerificationStatus,
    SearchProgressState,
)
from ..normalizer import dollars_to_cents, match_candidate_event
from ..security import redact_secrets, validate_marketplace_url
from .base import MarketplaceAdapter

logger = logging.getLogger(__name__)


class SeatGeekAdapter(MarketplaceAdapter):
    """Official SeatGeek Platform API v2 adapter (activates when SEATGEEK_CLIENT_ID is set)."""

    def is_configured(self) -> bool:
        return bool(settings.seatgeek_client_id)

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        if not self.is_configured():
            return self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.CREDENTIALS_REQUIRED,
                "Free SEATGEEK_CLIENT_ID required (developer.seatgeek.com). Direct search link provided.",
            )

        t0 = time.monotonic()
        cache_key = f"seatgeek:event:{canonical.id}"
        if not force_refresh:
            cached, is_stale, _ = self.db.cache_get(cache_key)
            if cached is not None and not is_stale:
                res = MarketplaceSearchResult.model_validate(cached)
                res.requested_quantity = quantity
                res.freshness = FreshnessStatus.CACHED
                return res

        try:
            start_gte = (canonical.start_time_utc - timedelta(hours=18)).strftime("%Y-%m-%dT%H:%M:%S")
            start_lte = (canonical.start_time_utc + timedelta(hours=18)).strftime("%Y-%m-%dT%H:%M:%S")
            params: dict[str, Any] = {
                "client_id": settings.seatgeek_client_id,
                "q": f"{canonical.away_team} {canonical.home_team}".strip(),
                "datetime_utc.gte": start_gte,
                "datetime_utc.lte": start_lte,
                "per_page": 10,
            }
            if settings.seatgeek_client_secret:
                params["client_secret"] = settings.seatgeek_client_secret

            resp = await self._rate_limited_get("https://api.seatgeek.com/2/events", params=params, retries=1)
            latency_ms = int((time.monotonic() - t0) * 1000)

            if resp.status_code in (401, 403):
                self.db.record_provider_result(self.id, False, latency_ms, f"Auth failed HTTP {resp.status_code}")
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.CREDENTIALS_REQUIRED,
                    f"SeatGeek API rejected credentials (HTTP {resp.status_code}). Check SEATGEEK_CLIENT_ID.",
                )
                res.latency_ms = latency_ms
                return res
            if resp.status_code == 429:
                self.db.record_provider_result(self.id, False, latency_ms, "Rate limited")
                res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.RATE_LIMITED, "SeatGeek API rate limited")
                res.latency_ms = latency_ms
                return res
            if resp.status_code != 200:
                raise RuntimeError(f"SeatGeek HTTP {resp.status_code}")

            data = resp.json()
            best = None
            for ev in data.get("events") or []:
                venue = ev.get("venue") or {}
                eval_res = match_candidate_event(
                    canonical,
                    ev.get("title") or "",
                    candidate_start=ev.get("datetime_utc"),
                    candidate_venue=venue.get("name"),
                    candidate_city=venue.get("city"),
                    candidate_state=venue.get("state"),
                    min_confidence=0.72,
                )
                if eval_res.accepted and (best is None or eval_res.confidence > best[0]):
                    best = (eval_res.confidence, ev, eval_res.reasons)

            if not best:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.NO_MATCH, "No confident SeatGeek API event match")
                res.latency_ms = latency_ms
                return res

            conf, ev, reasons = best
            stats = ev.get("stats") or {}
            low_cents = dollars_to_cents(stats.get("lowest_price"))
            high_cents = dollars_to_cents(stats.get("highest_price"))
            safe_url = validate_marketplace_url(ev.get("url"))
            venue = ev.get("venue") or {}
            mapping = MarketplaceEvent(
                marketplace=self.id,
                external_event_id=str(ev.get("id")),
                event_title=ev.get("title") or canonical.name,
                venue_name=venue.get("name"),
                city=venue.get("city"),
                state=venue.get("state"),
                event_url=safe_url,
                matching_confidence=conf,
                match_reasons=reasons,
                raw_ticket_count=stats.get("ticket_count"),
                raw_listing_count=stats.get("listing_count"),
                raw_starting_price_cents=low_cents,
                raw_max_price_cents=high_cents,
            )
            self.db.save_event_mapping(canonical.id, mapping)
            self.db.record_provider_result(self.id, True, latency_ms)

            # Treat fee status conservatively until explicitly confirmed via SeatGeek response headers/fields
            result = MarketplaceSearchResult(
                marketplace=self.id,
                marketplace_name=self.name,
                tier=self.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.COMPLETED,
                status=MarketplaceStatus.EVENT_STARTING_PRICES if low_cents is not None else MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                status_message="SeatGeek API v2 starting price retrieved (fee inclusion conservative until live-verified)",
                is_comparable=False,
                is_fallback_link_only=False,
                matched_event=mapping,
                advertised_starting_price=(
                    PriceSummary(
                        price_per_ticket_cents=low_cents,
                        max_price_cents=high_cents,
                        fee_inclusion_status=FeeInclusionStatus.FEE_STATUS_UNKNOWN,
                        price_verification_status=PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED,
                        fee_note="SeatGeek API v2 stats.lowest_price fee inclusion requires verification with active client_id",
                        ticket_count=stats.get("ticket_count"),
                        listing_count=stats.get("listing_count"),
                    )
                    if low_cents is not None
                    else None
                ),
                price_verification_status=(
                    PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED
                    if low_cents is not None
                    else PriceVerificationStatus.PRICE_UNAVAILABLE
                ),
                availability_status=(
                    AvailabilityStatus.EVENT_INVENTORY_UNVERIFIED_QTY
                    if (stats.get("ticket_count") or 0) > 0
                    else AvailabilityStatus.UNKNOWN
                ),
                purchase_url=safe_url or self.get_search_url(canonical),
                purchase_url_type="event" if safe_url else "search",
                freshness=FreshnessStatus.FRESH,
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=["Public SeatGeek API v2 does not expose individual seat listings or quantity split rules."],
            )
            self.db.cache_set(cache_key, result.model_dump(mode="json", by_alias=True), ttl_sec=settings.price_cache_ttl_sec, category="price")
            return result
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = redact_secrets(str(exc))
            self.db.record_provider_result(self.id, False, latency_ms, msg)
            res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.TEMPORARILY_UNAVAILABLE, "SeatGeek API error")
            res.progress_state = SearchProgressState.FAILED
            res.error_message = msg
            res.latency_ms = latency_ms
            return res


class TicketmasterAdapter(MarketplaceAdapter):
    """Official Ticketmaster Discovery API v2 adapter (activates when TICKETMASTER_API_KEY is set)."""

    def is_configured(self) -> bool:
        return bool(settings.ticketmaster_api_key)

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        if not self.is_configured():
            return self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.CREDENTIALS_REQUIRED,
                "Free TICKETMASTER_API_KEY required for Discovery API (live pricing requires Partner API approval). Direct search link provided.",
            )

        t0 = time.monotonic()
        try:
            start_gte = (canonical.start_time_utc - timedelta(hours=18)).strftime("%Y-%m-%dT%H:%M:%SZ")
            start_lte = (canonical.start_time_utc + timedelta(hours=18)).strftime("%Y-%m-%dT%H:%M:%SZ")
            params = {
                "apikey": settings.ticketmaster_api_key,
                "keyword": f"{canonical.away_team} {canonical.home_team}".strip(),
                "startDateTime": start_gte,
                "endDateTime": start_lte,
                "classificationName": "sports",
                "size": 10,
            }
            resp = await self._rate_limited_get("https://app.ticketmaster.com/discovery/v2/events.json", params=params, retries=1)
            latency_ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code in (401, 403):
                self.db.record_provider_result(self.id, False, latency_ms, f"HTTP {resp.status_code}")
                res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.CREDENTIALS_REQUIRED, "Ticketmaster API key rejected")
                res.latency_ms = latency_ms
                return res
            if resp.status_code == 429:
                self.db.record_provider_result(self.id, False, latency_ms, "Rate limited")
                res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.RATE_LIMITED, "Ticketmaster API rate limited")
                res.latency_ms = latency_ms
                return res
            if resp.status_code != 200:
                raise RuntimeError(f"Ticketmaster HTTP {resp.status_code}")

            data = resp.json()
            evs = (data.get("_embedded") or {}).get("events") or []
            best = None
            for ev in evs:
                venues = ((ev.get("_embedded") or {}).get("venues") or [{}])
                v = venues[0] if venues else {}
                dt_str = (ev.get("dates") or {}).get("start", {}).get("dateTime")
                eval_res = match_candidate_event(
                    canonical,
                    ev.get("name") or "",
                    candidate_start=dt_str,
                    candidate_venue=v.get("name"),
                    candidate_city=(v.get("city") or {}).get("name"),
                    candidate_state=(v.get("state") or {}).get("stateCode"),
                    min_confidence=0.72,
                )
                if eval_res.accepted and (best is None or eval_res.confidence > best[0]):
                    best = (eval_res.confidence, ev, v, eval_res.reasons)

            if not best:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.NO_MATCH, "No confident Ticketmaster Discovery match")
                res.latency_ms = latency_ms
                return res

            conf, ev, v, reasons = best
            safe_url = validate_marketplace_url(ev.get("url"))
            mapping = MarketplaceEvent(
                marketplace=self.id,
                external_event_id=str(ev.get("id")),
                event_title=ev.get("name") or canonical.name,
                venue_name=v.get("name"),
                city=(v.get("city") or {}).get("name"),
                state=(v.get("state") or {}).get("stateCode"),
                event_url=safe_url,
                matching_confidence=conf,
                match_reasons=reasons,
            )
            self.db.save_event_mapping(canonical.id, mapping)
            self.db.record_provider_result(self.id, True, latency_ms)

            # Note: Ticketmaster removed priceRanges from public Discovery API. Only show if present and flag as unverified.
            price_ranges = ev.get("priceRanges") or []
            adv = None
            ver_status = PriceVerificationStatus.PRICE_UNAVAILABLE
            msg = "Direct Ticketmaster event link verified (public Discovery API omits live ticket pricing)"
            if price_ranges and price_ranges[0].get("min") is not None:
                min_c = dollars_to_cents(price_ranges[0].get("min"))
                max_c = dollars_to_cents(price_ranges[0].get("max"))
                if min_c is not None:
                    adv = PriceSummary(
                        price_per_ticket_cents=min_c,
                        max_price_cents=max_c,
                        fee_inclusion_status=FeeInclusionStatus.FEE_STATUS_UNKNOWN,
                        price_verification_status=PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED,
                        fee_note="Legacy Discovery API priceRange; fees and live resale inventory not included",
                    )
                    ver_status = PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED
                    msg = "Ticketmaster Discovery event matched (legacy priceRange unverified)"

            return MarketplaceSearchResult(
                marketplace=self.id,
                marketplace_name=self.name,
                tier=self.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.COMPLETED,
                status=MarketplaceStatus.EVENT_DISCOVERY_ONLY if not adv else MarketplaceStatus.EVENT_STARTING_PRICES,
                status_message=msg,
                is_comparable=False,
                is_fallback_link_only=False,
                matched_event=mapping,
                advertised_starting_price=adv,
                price_verification_status=ver_status,
                availability_status=AvailabilityStatus.UNKNOWN,
                purchase_url=safe_url or self.get_search_url(canonical),
                purchase_url_type="event" if safe_url else "search",
                freshness=FreshnessStatus.FRESH,
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=["Ticketmaster live pricing & resale inventory require commercial Partner/Commerce API approval."],
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = redact_secrets(str(exc))
            self.db.record_provider_result(self.id, False, latency_ms, msg)
            res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.TEMPORARILY_UNAVAILABLE, "Ticketmaster API error")
            res.progress_state = SearchProgressState.FAILED
            res.error_message = msg
            res.latency_ms = latency_ms
            return res


class PartnerOAuthAdapter(MarketplaceAdapter):
    """Official OAuth 2.0 partner API adapter base for StubHub & Viagogo (same Viagogo/StubHub parent stack)."""

    def __init__(self, meta: dict[str, Any], token_url: str, search_url: str, client_id: str | None, client_secret: str | None, **kwargs: Any) -> None:
        super().__init__(meta, **kwargs)
        self.token_url = token_url
        self.api_search_url = search_url
        self.client_id = client_id
        self.client_secret = client_secret
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    async def _get_token(self) -> str:
        if self._access_token and time.time() < self._token_expires_at - 60:
            return self._access_token
        async with httpx.AsyncClient(timeout=httpx.Timeout(settings.request_timeout_sec)) as client:
            resp = await client.post(
                self.token_url,
                data={"grant_type": "client_credentials", "scope": "read:catalog"},
                auth=(self.client_id or "", self.client_secret or ""),
                headers={"User-Agent": settings.user_agent},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"OAuth token request failed (HTTP {resp.status_code})")
            payload = resp.json()
            self._access_token = payload["access_token"]
            self._token_expires_at = time.time() + int(payload.get("expires_in", 3600))
            return self._access_token

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        if not self.is_configured():
            env_list = " & ".join(self.env_vars)
            return self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.PARTNER_APPROVAL_REQUIRED,
                f"Partner/affiliate approval required ({env_list}). Direct search link provided.",
            )
        t0 = time.monotonic()
        try:
            token = await self._get_token()
            resp = await self._rate_limited_get(
                self.api_search_url,
                params={"q": f"{canonical.away_team} {canonical.home_team}".strip(), "page_size": 10},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                retries=1,
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            if resp.status_code != 200:
                raise RuntimeError(f"{self.name} API HTTP {resp.status_code}")
            data = resp.json()
            items = (data.get("_embedded") or {}).get("items") or []
            best = None
            for ev in items:
                venue = (ev.get("_embedded") or {}).get("venue") or {}
                eval_res = match_candidate_event(
                    canonical,
                    ev.get("name") or "",
                    candidate_start=ev.get("start_date"),
                    candidate_venue=venue.get("name"),
                    candidate_city=venue.get("city"),
                    candidate_state=venue.get("state_province"),
                    min_confidence=0.72,
                )
                if eval_res.accepted and (best is None or eval_res.confidence > best[0]):
                    best = (eval_res.confidence, ev, eval_res.reasons)
            if not best:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.NO_MATCH, f"No confident {self.name} API event match")
                res.latency_ms = latency_ms
                return res
            conf, ev, reasons = best
            min_price_obj = ev.get("min_ticket_price") or {}
            low_cents = dollars_to_cents(min_price_obj.get("amount"))
            web_url = ((ev.get("_links") or {}).get("event:webpage") or {}).get("href")
            safe_url = validate_marketplace_url(web_url)
            mapping = MarketplaceEvent(
                marketplace=self.id,
                external_event_id=str(ev.get("id")),
                event_title=ev.get("name") or canonical.name,
                event_url=safe_url,
                matching_confidence=conf,
                match_reasons=reasons,
                raw_starting_price_cents=low_cents,
            )
            self.db.save_event_mapping(canonical.id, mapping)
            self.db.record_provider_result(self.id, True, latency_ms)
            return MarketplaceSearchResult(
                marketplace=self.id,
                marketplace_name=self.name,
                tier=self.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.COMPLETED,
                status=MarketplaceStatus.EVENT_STARTING_PRICES if low_cents is not None else MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                status_message=f"{self.name} partner API starting price retrieved",
                is_comparable=False,
                is_fallback_link_only=False,
                matched_event=mapping,
                advertised_starting_price=(
                    PriceSummary(
                        price_per_ticket_cents=low_cents,
                        fee_inclusion_status=FeeInclusionStatus.FEE_STATUS_UNKNOWN,
                        price_verification_status=PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED,
                        fee_note="Verify mandatory fee inclusion on partner tier",
                    )
                    if low_cents is not None
                    else None
                ),
                price_verification_status=PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED if low_cents is not None else PriceVerificationStatus.PRICE_UNAVAILABLE,
                availability_status=AvailabilityStatus.UNKNOWN,
                purchase_url=safe_url or self.get_search_url(canonical),
                purchase_url_type="event" if safe_url else "search",
                freshness=FreshnessStatus.FRESH,
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = redact_secrets(str(exc))
            self.db.record_provider_result(self.id, False, latency_ms, msg)
            res = self._base_result(canonical, quantity, require_adjacent, MarketplaceStatus.TEMPORARILY_UNAVAILABLE, f"{self.name} API error")
            res.progress_state = SearchProgressState.FAILED
            res.error_message = msg
            res.latency_ms = latency_ms
            return res


class FallbackLinkAdapter(MarketplaceAdapter):
    """Honest fallback adapter for enterprise-only or closed-API marketplaces (AXS, TicketNetwork, TicketCity)."""

    def is_configured(self) -> bool:
        return False

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        msg_map = {
            "axs": "Enterprise AXS Anywhere API required (public HTML returns HTTP 403). Direct search link provided.",
            "ticketnetwork": "B2B Mercury API / Awin affiliate feed required (public requests rate-limited HTTP 429). Direct search link provided.",
            "ticketcity": "Legacy Affiliate API closed to new signups; no public event JSON-LD feed discovered. Direct site link provided.",
        }
        return self._base_result(
            canonical,
            quantity,
            require_adjacent,
            self.default_status,
            msg_map.get(self.id, "Direct link only — no public pricing integration available."),
        )
