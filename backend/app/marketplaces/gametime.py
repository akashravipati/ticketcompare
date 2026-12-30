from __future__ import annotations

import logging
import re
import time
from datetime import date
from typing import Any

from ..config import settings
from ..models import (
    AvailabilityStatus,
    CanonicalEvent,
    FreshnessStatus,
    GenderCategory,
    MarketplaceEvent,
    MarketplaceSearchResult,
    MarketplaceStatus,
    PriceVerificationStatus,
    SearchProgressState,
)
from ..normalizer import is_non_ticket_item, normalize_team_name, normalize_text, team_similarity
from ..security import redact_secrets, validate_marketplace_url
from .base import MarketplaceAdapter

logger = logging.getLogger(__name__)

_LOC_RE = re.compile(r"<loc>(https://gametime\.co/[^<]+)</loc>")
# Example:
# https://gametime.co/nba-basketball/bucks-at-lakers-tickets/1-17-2027-los-angeles-ca-crypto-com-arena/events/6a7e5df6a36677c597d030b8
_GT_URL_RE = re.compile(
    r"https://gametime\.co/([^/]+)/([^/]+)-tickets/(\d{1,2})-(\d{1,2})-(\d{4})-([^/]+)/events/([a-f0-9]+)"
)


def parse_gametime_sitemap(xml: str) -> list[dict[str, str]]:
    """Parse sports event entries from Gametime's public XML sitemap."""
    entries: list[dict[str, str]] = []
    for url in _LOC_RE.findall(xml):
        # Strictly skip any listings path (disallowed by robots.txt) and parking passes
        if "listings" in url.lower() or is_non_ticket_item(url):
            continue
        m = _GT_URL_RE.match(url)
        if not m:
            continue
        cat, matchup, mo, dy, yr, venue_city, ev_id = m.groups()
        entries.append({
            "url": url,
            "cat": cat,
            "matchup": matchup.replace("-", " "),
            "date": f"{int(yr):04d}-{int(mo):02d}-{int(dy):02d}",
            "venue_city": venue_city.replace("-", " "),
            "id": ev_id,
        })
    return entries


class GametimeAdapter(MarketplaceAdapter):
    """Live discovery-only Gametime adapter using public sport-events.xml sitemap.

    Respects robots.txt (Disallow: /*listings). Gametime event pages expose SportsEvent JSON-LD
    metadata without offers/pricing, so matches are surfaced as verified direct event links only.
    """

    async def _load_sitemap_index(self) -> list[dict[str, str]]:
        cache_key = "gametime:sitemap:sport_events_v1"
        cached, is_stale, _ = self.db.cache_get(cache_key, allow_stale=True)
        if cached is not None and not is_stale:
            return cached
        try:
            resp = await self._rate_limited_get("https://gametime.co/sitemap/sport-events.xml", timeout=15.0, retries=1)
            if resp.status_code == 200:
                entries = parse_gametime_sitemap(resp.text)
                if entries:
                    self.db.cache_set(cache_key, entries, ttl_sec=settings.sitemap_cache_ttl_sec, category="sitemap")
                    return entries
        except Exception as exc:
            logger.warning("Gametime sitemap fetch failed: %s", redact_secrets(str(exc)))
        return cached or []

    async def search_event_price(
        self,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> MarketplaceSearchResult:
        t0 = time.monotonic()
        try:
            # Check cached mapping first for instant response
            cached_map = self.db.get_event_mapping(canonical.id, self.id, max_age_sec=settings.mapping_cache_ttl_sec)
            if cached_map and cached_map.event_url and not force_refresh:
                latency_ms = int((time.monotonic() - t0) * 1000)
                return MarketplaceSearchResult(
                    marketplace=self.id,
                    marketplace_name=self.name,
                    tier=self.tier,
                    canonical_event_id=canonical.id,
                    requested_quantity=quantity,
                    require_adjacent=require_adjacent,
                    progress_state=SearchProgressState.COMPLETED,
                    status=MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                    status_message="Direct Gametime event link verified (no public pricing feed; /*listings disallowed)",
                    is_comparable=False,
                    is_fallback_link_only=False,
                    matched_event=cached_map,
                    price_verification_status=PriceVerificationStatus.PRICE_UNAVAILABLE,
                    availability_status=AvailabilityStatus.UNKNOWN,
                    purchase_url=cached_map.event_url,
                    purchase_url_type="event",
                    freshness=FreshnessStatus.CACHED,
                    latency_ms=latency_ms,
                    capabilities=self.get_capabilities(),
                    warnings=["Gametime does not expose public pricing in JSON-LD and disallows /*listings in robots.txt."],
                )

            entries = await self._load_sitemap_index()
            if not entries:
                latency_ms = int((time.monotonic() - t0) * 1000)
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                    "Gametime sitemap unavailable; direct search link provided",
                )
                res.latency_ms = latency_ms
                return res

            from zoneinfo import ZoneInfo

            try:
                local_date = canonical.start_time_utc.astimezone(ZoneInfo(canonical.local_timezone)).date()
            except Exception:
                local_date = canonical.start_time_utc.date()
            target_date_str = local_date.isoformat()

            # Pre-filter by exact local date (super fast!)
            day_entries = [e for e in entries if e["date"] == target_date_str]
            best: tuple[float, dict[str, str]] | None = None
            home_norm = normalize_team_name(canonical.home_team)
            away_norm = normalize_team_name(canonical.away_team)
            city_norm = normalize_text(canonical.city)

            for e in day_entries:
                matchup = e["matchup"]
                # Strict gender separation
                is_womens = "womens" in matchup or "women" in matchup or "wnba" in e["cat"]
                if canonical.gender == GenderCategory.MENS and is_womens:
                    continue
                if canonical.gender == GenderCategory.WOMENS and not is_womens:
                    continue

                parts = re.split(r"\s+(?:at|vs)\s+", matchup, maxsplit=1)
                if len(parts) != 2:
                    continue
                sim_a = team_similarity(away_norm, parts[0])
                sim_b = team_similarity(home_norm, parts[1])
                sim_swap_a = team_similarity(away_norm, parts[1])
                sim_swap_b = team_similarity(home_norm, parts[0])
                score = max((sim_a + sim_b) / 2.0, (sim_swap_a + sim_swap_b) / 2.0 * 0.96)
                min_side = max(min(sim_a, sim_b), min(sim_swap_a, sim_swap_b))
                if min_side < 0.65:
                    continue
                if city_norm and city_norm in normalize_text(e["venue_city"]):
                    score = min(0.99, score + 0.08)
                if score >= 0.78 and (best is None or score > best[0]):
                    best = (score, e)

            latency_ms = int((time.monotonic() - t0) * 1000)
            if not best:
                self.db.record_provider_result(self.id, True, latency_ms)
                res = self._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                    "No matching Gametime event in public sitemap; direct search link provided (no public pricing feed)",
                )
                res.latency_ms = latency_ms
                return res

            conf, e = best
            safe_url = validate_marketplace_url(e["url"])
            mapping = MarketplaceEvent(
                marketplace=self.id,
                external_event_id=e["id"],
                event_title=e["matchup"].title(),
                event_date_utc=canonical.start_time_utc,
                venue_name=e["venue_city"].title(),
                city=canonical.city,
                state=canonical.state,
                event_url=safe_url,
                matching_confidence=round(conf, 3),
                match_reasons=["gametime sport-events.xml sitemap match", f"date={e['date']}"],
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
                status=MarketplaceStatus.EVENT_DISCOVERY_ONLY,
                status_message="Direct Gametime event link verified (no public pricing feed; /*listings disallowed)",
                is_comparable=False,
                is_fallback_link_only=False,
                matched_event=mapping,
                price_verification_status=PriceVerificationStatus.PRICE_UNAVAILABLE,
                availability_status=AvailabilityStatus.UNKNOWN,
                purchase_url=safe_url or self.get_search_url(canonical),
                purchase_url_type="event" if safe_url else "search",
                freshness=FreshnessStatus.FRESH,
                latency_ms=latency_ms,
                capabilities=self.get_capabilities(),
                warnings=["Gametime does not expose public pricing in JSON-LD and disallows /*listings in robots.txt."],
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            msg = redact_secrets(str(exc))
            self.db.record_provider_result(self.id, False, latency_ms, msg)
            res = self._base_result(
                canonical,
                quantity,
                require_adjacent,
                MarketplaceStatus.TEMPORARILY_UNAVAILABLE,
                "Gametime lookup failed; direct search link provided",
            )
            res.progress_state = SearchProgressState.FAILED
            res.error_message = msg
            res.latency_ms = latency_ms
            return res
