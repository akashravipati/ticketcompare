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
from ..normalizer import (
    dollars_to_cents,
    is_non_ticket_item,
    match_candidate_event,
    normalize_team_name,
    team_similarity,
)
from ..security import redact_secrets, validate_marketplace_url
from .base import MarketplaceAdapter

logger = logging.getLogger(__name__)

_LD_JSON_RE = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
_PERFORMER_LINK_RE = re.compile(r'/(nba|nfl|nhl|mlb|mls|wnba|ncaa-basketball|ncaa-football|college|mma|soccer)/([a-z0-9-]+-tickets)/')


def extract_tickpick_performer_urls(html: str, canonical: CanonicalEvent) -> list[str]:
    """Find best matching TickPick performer page URLs from /search?q= HTML, respecting gender."""
    candidates: list[tuple[float, str]] = []
    seen: set[str] = set()
    target_teams = [canonical.home_team, canonical.away_team] if canonical.away_team else [canonical.home_team]
    league_hint_map = {
        "nba": {"nba"},
        "nfl": {"nfl"},
        "nhl": {"nhl"},
        "mlb": {"mlb"},
        "usa.1": {"mls", "soccer"},
        "wnba": {"wnba"},
        "mens-college-basketball": {"ncaa-basketball", "college"},
        "womens-college-basketball": {"ncaa-basketball", "college"},
        "college-football": {"ncaa-football", "college"},
        "ufc": {"mma"},
    }
    preferred_cats = league_hint_map.get(canonical.league_slug, set())

    for cat, slug in _PERFORMER_LINK_RE.findall(html):
        path = f"/{cat}/{slug}/"
        if path in seen:
            continue
        seen.add(path)
        if is_non_ticket_item(slug):
            continue
        slug_is_womens = "womens" in slug or "women" in slug or cat == "wnba"
        if canonical.gender == GenderCategory.MENS and slug_is_womens:
            continue
        if canonical.gender == GenderCategory.WOMENS and not slug_is_womens:
            continue

        # Score slug against home team first (home team pages always list home games!)
        slug_clean = slug.replace("-tickets", "").replace("-basketball", "").replace("-football", "").replace("-", " ")
        best_sim = 0.0
        for idx, team in enumerate(target_teams):
            if not team:
                continue
            sim = team_similarity(team, slug_clean)
            if idx == 0:
                sim += 0.05  # Prefer home team's schedule page
            best_sim = max(best_sim, sim)

        if best_sim < 0.72:
            continue
        if preferred_cats and cat in preferred_cats:
            best_sim += 0.08
        # Guard against generic sport mismatch on college teams
        if "basketball" in canonical.sport.lower() and "football" in slug:
            continue
        if "football" in canonical.sport.lower() and "basketball" in slug:
            continue
        if "baseball" in slug and canonical.sport.lower() != "baseball":
            continue
        candidates.append((best_sim, f"https://www.tickpick.com{path}"))

    candidates.sort(key=lambda x: -x[0])
    return [url for _, url in candidates[:2]]


def parse_tickpick_jsonld_events(html: str) -> list[dict[str, Any]]:
    """Parse all SportsEvent JSON-LD blocks from a TickPick performer page."""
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
            if item.get("@type") != "SportsEvent":
                continue
            offers = item.get("offers") or {}
            loc = item.get("location") or {}
            addr = loc.get("address") or {}
            events.append({
                "name": item.get("name") or "",
                "startDate": item.get("startDate"),
                "venue": loc.get("name"),
                "city": addr.get("addressLocality"),
                "state": addr.get("addressRegion"),
                "url": offers.get("url") or item.get("url"),
                "lowPrice": offers.get("lowPrice") if offers.get("lowPrice") is not None else offers.get("price"),
                "highPrice": offers.get("highPrice"),
                "availability": offers.get("availability"),
                "validFrom": offers.get("validFrom"),
                "currency": offers.get("priceCurrency") or "USD",
            })
    return events


class TickPickAdapter(MarketplaceAdapter):
    """Live TickPick adapter using public /search?q= + performer page JSON-LD (robots.txt compliant).

    Note: Individual TickPick event pages return HTTP 403 and /ajax/ is disallowed by robots.txt.
    We strictly avoid both and use only HTTP 200 performer pages with Schema.org SportsEvent JSON-LD.
    """

    async def _resolve_performer_urls(self, canonical: CanonicalEvent) -> list[str]:
        team_key = normalize_team_name(canonical.home_team or canonical.name)
        cache_key = f"tickpick:perf:{canonical.league_slug}:{canonical.gender}:{team_key}"
        cached, is_stale, _ = self.db.cache_get(cache_key)
        if cached and not is_stale:
            return cached

        search_term = canonical.home_team
        if "basketball" in canonical.sport.lower() and "college" in canonical.league_slug:
            suffix = "womens basketball" if canonical.gender == GenderCategory.WOMENS else "basketball"
            search_term = f"{canonical.home_team} {suffix}"
        elif "football" in canonical.sport.lower() and "college" in canonical.league_slug:
            search_term = f"{canonical.home_team} football"

        resp = await self._rate_limited_get(f"https://www.tickpick.com/search?q={quote_plus(search_term)}", retries=1)
        if resp.status_code != 200:
            return []
        urls = extract_tickpick_performer_urls(resp.text, canonical)
        if urls:
            self.db.cache_set(cache_key, urls, ttl_sec=settings.team_directory_cache_ttl_sec, category="performer")
        return urls

    async def _fetch_performer_events(self, performer_url: str, force_refresh: bool) -> tuple[list[dict[str, Any]] | None, FreshnessStatus, float | None]:
        cache_key = f"tickpick:events:{performer_url}"
        cached, is_stale, created_ts = self.db.cache_get(cache_key, allow_stale=True)
        if cached is not None and not is_stale and not force_refresh:
            return cached, FreshnessStatus.CACHED, created_ts
        resp = await self._rate_limited_get(performer_url, retries=1)
        if resp.status_code == 200:
            evs = parse_tickpick_jsonld_events(resp.text)
            self.db.cache_set(cache_key, evs, ttl_sec=settings.price_cache_ttl_sec, category="price")
            return evs, FreshnessStatus.FRESH, time.time()
        if cached is not None:
            return cached, FreshnessStatus.FAILED_REFRESH, created_ts
        return None, FreshnessStatus.UNAVAILABLE, None

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        t0 = time.monotonic()
        try:
            performer_urls = await self._resolve_performer_urls(canonical)
            if not performer_urls:
                latency_ms = int((time.monotonic() - t0) * 1000)
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.NO_MATCH,
                    "Could not resolve a matching TickPick performer page",
                )
                res.latency_ms = latency_ms
                return res

            best_match: tuple[float, dict[str, Any], list[str], FreshnessStatus, float | None] | None = None
            for perf_url in performer_urls:
                events, freshness, created_ts = await self._fetch_performer_events(perf_url, force_refresh)
                if not events:
                    continue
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
                        if best_match is None or eval_res.confidence > best_match[0]:
                            best_match = (eval_res.confidence, ev, eval_res.reasons, freshness, created_ts)
                if best_match and best_match[0] >= 0.85:
                    break

            latency_ms = int((time.monotonic() - t0) * 1000)
            if not best_match:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.NO_MATCH,
                    "No confident TickPick event match found on performer schedule",
                )
                res.latency_ms = latency_ms
                return res

            conf, ev, reasons, freshness, created_ts = best_match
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
            warnings = [
                "Individual seat listings and quantity/split rules are not available via TickPick public JSON-LD; verify availability at checkout."
            ]
            if freshness == FreshnessStatus.FAILED_REFRESH:
                warnings.append("Live refresh failed; displaying previously cached price.")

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
                    "All-in starting price retrieved (no buyer service fees)"
                    if low_cents is not None
                    else "Event matched on TickPick (no price currently listed)"
                ),
                is_comparable=low_cents is not None,
                is_fallback_link_only=False,
                matched_event=mapping,
                advertised_starting_price=(
                    PriceSummary(
                        price_per_ticket_cents=low_cents,
                        base_price_cents=low_cents,  # TickPick charges $0 buyer service fee
                        mandatory_fees_cents=0,  # Explicitly documented policy: no buyer fees
                        taxes_cents=None,  # Government taxes remain unknown
                        max_price_cents=high_cents,
                        estimated_total_cents=low_cents * quantity,
                        fee_inclusion_status=FeeInclusionStatus.ALL_IN_TAXES_UNKNOWN,
                        price_verification_status=PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
                        fee_note="TickPick charges no buyer-side service fees (all-in price; taxes excluded/unknown)",
                    )
                    if low_cents is not None
                    else None
                ),
                price_verification_status=(
                    PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN
                    if low_cents is not None
                    else PriceVerificationStatus.PRICE_UNAVAILABLE
                ),
                availability_status=(
                    AvailabilityStatus.IN_STOCK_UNVERIFIED_QTY
                    if in_stock
                    else AvailabilityStatus.UNKNOWN
                ),
                purchase_url=safe_url or self.get_search_url(canonical),
                purchase_url_type="event" if safe_url else "search",
                freshness=freshness,
                retrieved_at=retrieved_dt,
                provider_updated_at=ev.get("validFrom"),
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=warnings,
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = redact_secrets(str(exc))
            logger.warning("TickPick adapter error: %s", msg)
            self.db.record_provider_result(self.id, False, latency_ms, msg)
            res = self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.TEMPORARILY_UNAVAILABLE,
                "TickPick request failed; direct search link provided",
            )
            res.progress_state = SearchProgressState.FAILED
            res.error_message = msg
            res.latency_ms = latency_ms
            return res
