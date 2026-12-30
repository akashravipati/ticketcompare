from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from ..config import settings
from ..models import (
    AdjacencyStatus,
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
    TicketListing,
)
from ..normalizer import (
    compute_fee_delta_cents,
    dollars_to_cents,
    extract_restrictions,
    is_non_ticket_item,
    match_candidate_event,
)
from ..security import redact_secrets, strip_affiliate_query
from .base import MarketplaceAdapter

logger = logging.getLogger(__name__)

_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def parse_vividseats_ssr(html: str) -> dict[str, Any] | None:
    """Extract production pricing, fee breakdown, and sample topDeals from Vivid Seats SSR __NEXT_DATA__."""
    m = _NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        nd = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    pp = (nd.get("props") or {}).get("pageProps") or {}
    pd = (pp.get("initialProductionDetailsData") or {}).get("data") or {}
    if not pd or not pd.get("id"):
        return None
    top_deals_raw = ((pp.get("initialTopDealListingsData") or {}).get("data") or {}).get("topDeals") or []
    return {
        "production": pd,
        "top_deals": top_deals_raw,
        "price_updated_at": pp.get("priceUpdatedAt"),
    }


class VividSeatsAdapter(MarketplaceAdapter):
    """Live Vivid Seats adapter using ESPN-verified production ID + SSR __NEXT_DATA__ enrichment."""

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        t0 = time.monotonic()
        cache_key = f"vividseats:prod_ssr:{canonical.id}"

        # 1. Resolve Vivid Seats mapping from canonical event or DB
        mapping = canonical.marketplace_mappings.get("vividseats") or self.db.get_event_mapping(
            canonical.id, "vividseats", max_age_sec=settings.mapping_cache_ttl_sec
        )
        if not mapping or not mapping.event_url:
            latency_ms = int((time.monotonic() - t0) * 1000)
            res = self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.NO_MATCH,
                "No verified Vivid Seats event link available for this game yet",
            )
            res.latency_ms = latency_ms
            return res

        clean_url = strip_affiliate_query(mapping.event_url, {"wsUser"}) or mapping.event_url
        cached_payload, is_stale, created_ts = self.db.cache_get(cache_key, allow_stale=True)
        freshness = FreshnessStatus.FRESH
        ssr_data: dict[str, Any] | None = None
        warnings: list[str] = []

        if cached_payload is not None and not is_stale and not force_refresh:
            ssr_data = cached_payload
            freshness = FreshnessStatus.CACHED
        else:
            try:
                resp = await self._rate_limited_get(clean_url, retries=1)
                if resp.status_code == 200:
                    parsed = parse_vividseats_ssr(resp.text)
                    if parsed:
                        ssr_data = parsed
                        self.db.cache_set(cache_key, parsed, ttl_sec=settings.price_cache_ttl_sec, category="price")
                        freshness = FreshnessStatus.FRESH
                    else:
                        warnings.append("SSR details unavailable; using ESPN ticket feed starting price")
                elif resp.status_code == 429:
                    warnings.append("Vivid Seats rate-limited live refresh")
                    if cached_payload:
                        ssr_data = cached_payload
                        freshness = FreshnessStatus.FAILED_REFRESH
                else:
                    warnings.append(f"Vivid Seats live page returned HTTP {resp.status_code}")
                    if cached_payload:
                        ssr_data = cached_payload
                        freshness = FreshnessStatus.FAILED_REFRESH
            except Exception as exc:
                msg = redact_secrets(str(exc))
                logger.warning("VividSeats SSR fetch failed for %s: %s", clean_url, msg)
                if cached_payload:
                    ssr_data = cached_payload
                    freshness = FreshnessStatus.FAILED_REFRESH
                    warnings.append("Refresh failed; showing previously cached prices")
                else:
                    warnings.append("Live page refresh unavailable; using ESPN ticket feed starting price")

        latency_ms = int((time.monotonic() - t0) * 1000)

        # Build result from SSR data (richest: explicit base vs all-in + sample topDeals)
        if ssr_data and ssr_data.get("production"):
            pd = ssr_data["production"]
            pd_name = pd.get("name") or mapping.event_title
            pd_venue = (pd.get("venue") or {}).get("name") or mapping.venue_name
            pd_city = (pd.get("venue") or {}).get("city") or mapping.city
            pd_date = pd.get("utcDate") or pd.get("localDate")

            # Re-verify match against live SSR event metadata
            check = match_candidate_event(canonical, pd_name, candidate_start=pd_date, candidate_venue=pd_venue, candidate_city=pd_city, min_confidence=0.70)
            if not check.accepted:
                self.db.record_provider_result(self.id, False, latency_ms, "SSR event mismatch rejected")
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.NO_MATCH,
                    f"Vivid Seats candidate rejected ({', '.join(check.reasons[:2])})",
                )
                res.latency_ms = latency_ms
                return res

            base_cents = dollars_to_cents(pd.get("minPrice"))
            aip_cents = dollars_to_cents(pd.get("minAipPrice"))
            max_aip_cents = dollars_to_cents(pd.get("maxAipPrice"))
            max_base_cents = dollars_to_cents(pd.get("maxPrice"))
            show_aip = bool(pd.get("showAip"))
            ticket_count = int(pd["ticketCount"]) if pd.get("ticketCount") is not None else None
            listing_count = int(pd["listingCount"]) if pd.get("listingCount") is not None else None

            # Detect non-admission pass pollution in topDeals & minAipPrice!
            # Real-world bug caught during validation: Rockets @ Lakers had minPrice=$148.20,
            # minAipPrice=$90.00, and topDeals included "Lexus Club Pass (No Admission)" row="PASS" at $92.00!
            filtered_out_passes: list[str] = []
            sample_listings: list[TicketListing] = []
            min_non_admission_deal_cents: int | None = None
            for idx, deal in enumerate(ssr_data.get("top_deals") or []):
                sec = str(deal.get("section") or "").strip() or None
                row = str(deal.get("row") or "").strip() or None
                d_cents = dollars_to_cents(deal.get("price"))
                if is_non_ticket_item(sec) or (row and row.upper() == "PASS"):
                    filtered_out_passes.append(f"{sec or 'Pass'} (${d_cents / 100:.2f})" if d_cents else (sec or "Non-admission pass"))
                    if d_cents is not None:
                        min_non_admission_deal_cents = d_cents if min_non_admission_deal_cents is None else min(min_non_admission_deal_cents, d_cents)
                    continue
                if d_cents is None:
                    continue
                restrictions = extract_restrictions(sec)
                sample_listings.append(
                    TicketListing(
                        id=f"vs_{pd.get('id')}_deal_{idx}",
                        external_listing_id=f"{pd.get('id')}-deal-{idx}",
                        marketplace=self.id,
                        canonical_event_id=canonical.id,
                        section=sec,
                        row=row,
                        available_quantity=None,
                        adjacency_status=AdjacencyStatus.SINGLE_TICKET if quantity == 1 else AdjacencyStatus.UNKNOWN,
                        base_price_cents=None,
                        mandatory_fees_cents=None,
                        taxes_cents=None,
                        all_in_price_cents=d_cents if show_aip else None,
                        total_price_cents=(d_cents * quantity) if show_aip else None,
                        fee_inclusion_status=FeeInclusionStatus.ALL_IN_TAXES_UNKNOWN if show_aip else FeeInclusionStatus.FEE_STATUS_UNKNOWN,
                        price_verification_status=PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN if show_aip else PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED,
                        deal_score=float(deal["score"]) if deal.get("score") is not None else None,
                        is_sample_deal=True,
                        restrictions=restrictions,
                        purchase_url=clean_url,
                        is_exact_event_url=True,
                    )
                )
            sample_listings.sort(key=lambda l: (l.all_in_price_cents or 10**9))

            aip_polluted = False
            if aip_cents is not None and base_cents is not None and aip_cents < base_cents:
                aip_polluted = True
            elif (
                aip_cents is not None
                and min_non_admission_deal_cents is not None
                and abs(aip_cents - min_non_admission_deal_cents) <= max(500, int(aip_cents * 0.15))
            ):
                aip_polluted = True

            if aip_polluted:
                pass_label = filtered_out_passes[0] if filtered_out_passes else "non-admission pass"
                warnings.append(
                    f"Starting price ${aip_cents / 100:.2f} appears skewed by a non-admission item ({pass_label}); excluded from cheapest comparable admission ranking."
                )
                if base_cents is not None and (aip_cents is None or base_cents > aip_cents):
                    unit_cents = base_cents
                    fee_delta = None
                    fee_status = FeeInclusionStatus.BASE_BEFORE_FEES
                    ver_status = PriceVerificationStatus.PRICE_BEFORE_MANDATORY_FEES
                    fee_note = (
                        f"Base admission price (${base_cents / 100:.2f}) before mandatory fees; advertised all-in (${aip_cents / 100:.2f}) excluded due to non-admission pass"
                        if aip_cents is not None
                        else "Base admission price before mandatory fees"
                    )
                    max_cents = max_base_cents
                else:
                    unit_cents = aip_cents
                    fee_delta = None
                    fee_status = FeeInclusionStatus.FEE_STATUS_UNKNOWN
                    ver_status = PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED
                    fee_note = "Potentially includes non-admission pass; excluded from admission ranking"
                    max_cents = max_aip_cents
            elif aip_cents is not None and (show_aip or aip_cents >= (base_cents or 0)):
                unit_cents = aip_cents
                fee_delta = compute_fee_delta_cents(aip_cents, base_cents)
                fee_status = FeeInclusionStatus.ALL_IN_TAXES_UNKNOWN
                ver_status = PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN
                fee_note = (
                    f"Includes est. ${fee_delta / 100:.2f} mandatory fees (base ${base_cents / 100:.2f}); taxes excluded/unknown"
                    if fee_delta is not None and base_cents is not None
                    else "All-in price including mandatory fees; taxes excluded/unknown"
                )
                max_cents = max_aip_cents
                if filtered_out_passes:
                    warnings.append(f"Excluded non-admission item(s) from top deals: {', '.join(filtered_out_passes[:2])}.")
            elif base_cents is not None:
                unit_cents = base_cents
                fee_delta = None
                fee_status = FeeInclusionStatus.BASE_BEFORE_FEES
                ver_status = PriceVerificationStatus.PRICE_BEFORE_MANDATORY_FEES
                fee_note = "Base price before mandatory fees — not directly comparable to all-in prices"
                max_cents = max_base_cents
            else:
                unit_cents = mapping.raw_starting_price_cents
                fee_delta = None
                fee_status = FeeInclusionStatus.FEE_STATUS_UNKNOWN
                ver_status = PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED
                fee_note = "Price returned without fee inclusion indicator"
                max_cents = mapping.raw_max_price_cents

            retrieved_dt = (
                datetime.fromtimestamp(created_ts, tz=timezone.utc)
                if freshness in (FreshnessStatus.CACHED, FreshnessStatus.FAILED_REFRESH) and created_ts
                else datetime.now(timezone.utc)
            )
            verified_mapping = mapping.model_copy(
                update={
                    "event_title": pd_name,
                    "venue_name": pd_venue,
                    "city": pd_city,
                    "event_url": clean_url,
                    "matching_confidence": round(max(mapping.matching_confidence, check.confidence), 3),
                    "raw_ticket_count": ticket_count,
                    "raw_listing_count": listing_count,
                }
            )
            self.db.save_event_mapping(canonical.id, verified_mapping)
            self.db.record_provider_result(self.id, True, latency_ms)

            warnings.append("Seat-level quantity & split rules cannot be verified on public SSR data; verify at checkout.")

            return MarketplaceSearchResult(
                marketplace=self.id,
                marketplace_name=self.name,
                tier=self.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.COMPLETED,
                status=MarketplaceStatus.EVENT_STARTING_PRICES,
                status_message=(
                    f"All-in starting price verified ({ticket_count} tickets across {listing_count} listings)"
                    if ticket_count is not None and listing_count is not None
                    else "All-in starting price retrieved from Vivid Seats"
                ),
                is_comparable=ver_status == PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
                is_fallback_link_only=False,
                matched_event=verified_mapping,
                eligible_listings=sample_listings,
                cheapest_eligible_listing=None,  # topDeals are sample highlights, NOT guaranteed cheapest individual listing
                advertised_starting_price=PriceSummary(
                    price_per_ticket_cents=unit_cents,
                    base_price_cents=base_cents,
                    mandatory_fees_cents=fee_delta,
                    taxes_cents=None,
                    max_price_cents=max_cents,
                    estimated_total_cents=(
                        (unit_cents * quantity)
                        if unit_cents is not None and ver_status == PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN
                        else None
                    ),
                    fee_inclusion_status=fee_status,
                    price_verification_status=ver_status,
                    fee_note=fee_note,
                    ticket_count=ticket_count,
                    listing_count=listing_count,
                ),
                price_verification_status=ver_status,
                availability_status=(
                    AvailabilityStatus.EVENT_INVENTORY_UNVERIFIED_QTY
                    if (ticket_count or 0) > 0
                    else AvailabilityStatus.SOLD_OUT if ticket_count == 0 else AvailabilityStatus.UNKNOWN
                ),
                purchase_url=clean_url,
                purchase_url_type="event",
                freshness=freshness,
                retrieved_at=retrieved_dt,
                provider_updated_at=ssr_data.get("price_updated_at"),
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=warnings,
            )

        # Fallback: ESPN's embedded Vivid Seats starting price (still verified all-in on our PoC!)
        if mapping.raw_starting_price_cents is not None:
            self.db.record_provider_result(self.id, True, latency_ms)
            unit_cents = mapping.raw_starting_price_cents
            warnings.append("Retrieved from ESPN ticket feed (SSR breakdown temporarily unavailable). Verify exact fee breakdown & quantity at checkout.")
            return MarketplaceSearchResult(
                marketplace=self.id,
                marketplace_name=self.name,
                tier=self.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.COMPLETED,
                status=MarketplaceStatus.EVENT_STARTING_PRICES,
                status_message="Starting price retrieved via ESPN Vivid Seats feed",
                is_comparable=True,
                is_fallback_link_only=False,
                matched_event=mapping,
                advertised_starting_price=PriceSummary(
                    price_per_ticket_cents=unit_cents,
                    base_price_cents=None,
                    mandatory_fees_cents=None,
                    taxes_cents=None,
                    max_price_cents=mapping.raw_max_price_cents,
                    estimated_total_cents=unit_cents * quantity,
                    fee_inclusion_status=FeeInclusionStatus.ALL_IN_TAXES_UNKNOWN,
                    price_verification_status=PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
                    fee_note="Matches Vivid Seats minAipPrice in validation; taxes excluded/unknown",
                    ticket_count=mapping.raw_ticket_count,
                    listing_count=mapping.raw_listing_count,
                ),
                price_verification_status=PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
                availability_status=AvailabilityStatus.EVENT_INVENTORY_UNVERIFIED_QTY,
                purchase_url=clean_url,
                purchase_url_type="event",
                freshness=FreshnessStatus.FRESH,
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=warnings,
            )

        self.db.record_provider_result(self.id, False, latency_ms, "No price data returned")
        res = self._base_result(
            canonical,
            quantity,
            require_adjacent,
            MarketplaceStatus.TEMPORARILY_UNAVAILABLE,
            "Vivid Seats matched event but no price data was available",
        )
        res.purchase_url = clean_url
        res.purchase_url_type = "event"
        res.is_fallback_link_only = False
        res.matched_event = mapping
        res.latency_ms = latency_ms
        return res
