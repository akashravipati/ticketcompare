from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from ..config import settings
from ..models import (
    AvailabilityStatus,
    CanonicalEvent,
    FeeInclusionStatus,
    FreshnessStatus,
    GenderCategory,
    MarketplaceEvent,
    MarketplaceSearchResult,
    MarketplaceStatus,
    PriceSummary,
    PriceVerificationStatus,
    SearchProgressState,
)
from ..normalizer import dollars_to_cents, is_non_ticket_item, match_candidate_event
from ..security import redact_secrets, validate_marketplace_url
from .base import MarketplaceAdapter

logger = logging.getLogger(__name__)

_LD_JSON_RE = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)


def parse_ticketsmarter_jsonld(html: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in _LD_JSON_RE.findall(html):
        raw = block.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            t = str(item.get("@type") or "")
            if "Event" not in t:
                continue
            name = item.get("name") or ""
            if is_non_ticket_item(name):
                continue
            offers = item.get("offers") or {}
            loc = item.get("location") or {}
            addr = loc.get("address") or {}
            events.append({
                "name": name,
                "startDate": item.get("startDate"),
                "venue": loc.get("name"),
                "city": addr.get("addressLocality"),
                "state": addr.get("addressRegion"),
                "url": offers.get("url") or item.get("url"),
                "lowPrice": offers.get("lowPrice") if offers.get("lowPrice") is not None else offers.get("price"),
                "highPrice": offers.get("highPrice"),
                "availability": offers.get("availability"),
                "validFrom": offers.get("validFrom"),
            })
    return events


class TicketSmarterAdapter(MarketplaceAdapter):
    """Live TicketSmarter adapter via public /search?q= Schema.org JSON-LD.

    IMPORTANT: Our PoC found TicketSmarter's JSON-LD lowPrice sits ~14–17% above Vivid Seats'
    wholesale base price and below both Vivid Seats' and TickPick's confirmed all-in prices.
    Because mandatory fee inclusion is UNVERIFIED, results are explicitly classified as
    ESTIMATED_OR_UNVERIFIED / FEE_STATUS_UNKNOWN and are NOT ranked against confirmed all-in prices.
    """

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        t0 = time.monotonic()
        parts = [canonical.away_team, canonical.home_team] if canonical.away_team else [canonical.home_team]
        if canonical.gender == GenderCategory.WOMENS and "women" not in " ".join(parts).lower():
            parts.append("womens")
        query = " ".join(p for p in parts if p)
        cache_key = f"ticketsmarter:search:{query.lower()}"

        try:
            cached, is_stale, created_ts = self.db.cache_get(cache_key, allow_stale=True)
            freshness = FreshnessStatus.FRESH
            events: list[dict[str, Any]] | None = None

            if cached is not None and not is_stale and not force_refresh:
                events = cached
                freshness = FreshnessStatus.CACHED
            else:
                resp = await self._rate_limited_get(f"https://www.ticketsmarter.com/search?q={quote_plus(query)}", retries=1)
                if resp.status_code == 200:
                    events = parse_ticketsmarter_jsonld(resp.text)
                    self.db.cache_set(cache_key, events, ttl_sec=settings.price_cache_ttl_sec, category="price")
                    freshness = FreshnessStatus.FRESH
                    created_ts = time.time()
                elif cached is not None:
                    events = cached
                    freshness = FreshnessStatus.FAILED_REFRESH

            latency_ms = int((time.monotonic() - t0) * 1000)
            if not events:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.NO_MATCH,
                    "No matching TicketSmarter event returned for search query",
                )
                res.latency_ms = latency_ms
                return res

            best: tuple[float, dict[str, Any], list[str]] | None = None
            for ev in events:
                eval_res = match_candidate_event(
                    canonical,
                    ev.get("name") or "",
                    candidate_start=ev.get("startDate"),
                    candidate_venue=ev.get("venue"),
                    candidate_city=ev.get("city"),
                    candidate_state=ev.get("state"),
                    min_confidence=0.72,
                )
                if eval_res.accepted:
                    if best is None or eval_res.confidence > best[0]:
                        best = (eval_res.confidence, ev, eval_res.reasons)

            if not best:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.NO_MATCH,
                    "TicketSmarter candidates did not meet event matching confidence threshold",
                )
                res.latency_ms = latency_ms
                return res

            conf, ev, reasons = best
            safe_url = validate_marketplace_url(ev.get("url"))
            m_ext = re.search(r"/(\d+)/?$", safe_url or "")
            ext_id = m_ext.group(1) if m_ext else (safe_url or canonical.id)
            low_cents = dollars_to_cents(ev.get("lowPrice"))
            high_cents = dollars_to_cents(ev.get("highPrice"))
            in_stock = "InStock" in str(ev.get("availability") or "")

            mapping = MarketplaceEvent(
                marketplace=self.id,
                external_event_id=ext_id,
                event_title=ev.get("name") or canonical.name,
                venue_name=ev.get("venue"),
                city=ev.get("city"),
                state=ev.get("state"),
                event_url=safe_url,
                matching_confidence=conf,
                match_reasons=reasons,
                raw_starting_price_cents=low_cents,
                raw_max_price_cents=high_cents,
            )
            self.db.save_event_mapping(canonical.id, mapping)
            self.db.record_provider_result(self.id, True, latency_ms)

            retrieved_dt = (
                datetime.fromtimestamp(created_ts, tz=timezone.utc)
                if freshness in (FreshnessStatus.CACHED, FreshnessStatus.FAILED_REFRESH) and created_ts
                else datetime.now(timezone.utc)
            )

            return MarketplaceSearchResult(
                marketplace=self.id,
                marketplace_name=self.name,
                tier=self.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.COMPLETED,
                status=MarketplaceStatus.EVENT_STARTING_PRICES if low_cents is not None else MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                status_message=(
                    "Starting price retrieved (fee inclusion unverified — shown separately)"
                    if low_cents is not None
                    else "Event matched on TicketSmarter"
                ),
                is_comparable=False,  # CRITICAL: never mix unverified-fee JSON-LD into verified all-in ranking!
                is_fallback_link_only=False,
                matched_event=mapping,
                advertised_starting_price=(
                    PriceSummary(
                        price_per_ticket_cents=low_cents,
                        base_price_cents=None,
                        mandatory_fees_cents=None,  # NEVER assume unknown fees are 0!
                        taxes_cents=None,
                        max_price_cents=high_cents,
                        estimated_total_cents=None,  # Cannot compute reliable all-in total when fees unknown
                        fee_inclusion_status=FeeInclusionStatus.FEE_STATUS_UNKNOWN,
                        price_verification_status=PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED,
                        fee_note="Fee inclusion unverified in TicketSmarter JSON-LD; additional mandatory fees may apply at checkout",
                    )
                    if low_cents is not None
                    else None
                ),
                price_verification_status=(
                    PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED
                    if low_cents is not None
                    else PriceVerificationStatus.PRICE_UNAVAILABLE
                ),
                availability_status=AvailabilityStatus.IN_STOCK_UNVERIFIED_QTY if in_stock else AvailabilityStatus.UNKNOWN,
                purchase_url=safe_url or self.get_search_url(canonical),
                purchase_url_type="event" if safe_url else "search",
                freshness=freshness,
                retrieved_at=retrieved_dt,
                provider_updated_at=None,  # JSON-LD validFrom is listing publish date, not price refresh time
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=[
                    "TicketSmarter JSON-LD lowPrice does not confirm mandatory fee inclusion; excluded from cheapest verified all-in ranking.",
                    "Ticket quantity & split eligibility unverified.",
                ],
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = redact_secrets(str(exc))
            logger.warning("TicketSmarter adapter error: %s", msg)
            self.db.record_provider_result(self.id, False, latency_ms, msg)
            res = self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.TEMPORARILY_UNAVAILABLE,
                "TicketSmarter request failed; direct search link provided",
            )
            res.progress_state = SearchProgressState.FAILED
            res.error_message = msg
            res.latency_ms = latency_ms
            return res
