from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from rapidfuzz import fuzz

from .config import settings
from .db import LocalDatabase, get_db
from .models import (
    CanonicalEvent,
    EventStatus,
    GenderCategory,
    MarketplaceEvent,
)
from .normalizer import (
    ParsedQuery,
    detect_gender,
    dollars_to_cents,
    expand_team_tokens,
    is_non_ticket_item,
    match_candidate_event,
    normalize_text,
    parse_search_query,
    team_similarity,
)
from .security import strip_affiliate_query

logger = logging.getLogger(__name__)

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"

LEAGUE_DEFS: list[dict[str, str]] = [
    {"slug": "mens-college-basketball", "path": "basketball/mens-college-basketball", "sport": "Basketball", "league": "NCAA Men's Basketball", "gender": "mens"},
    {"slug": "nba", "path": "basketball/nba", "sport": "Basketball", "league": "NBA", "gender": "mens"},
    {"slug": "nhl", "path": "hockey/nhl", "sport": "Hockey", "league": "NHL", "gender": "mens"},
    {"slug": "nfl", "path": "football/nfl", "sport": "Football", "league": "NFL", "gender": "mens"},
    {"slug": "college-football", "path": "football/college-football", "sport": "Football", "league": "NCAA Football", "gender": "mens"},
    {"slug": "womens-college-basketball", "path": "basketball/womens-college-basketball", "sport": "Basketball", "league": "NCAA Women's Basketball", "gender": "womens"},
    {"slug": "mlb", "path": "baseball/mlb", "sport": "Baseball", "league": "MLB", "gender": "mens"},
    {"slug": "wnba", "path": "basketball/wnba", "sport": "Basketball", "league": "WNBA", "gender": "womens"},
    {"slug": "usa.1", "path": "soccer/usa.1", "sport": "Soccer", "league": "MLS", "gender": "mens"},
    {"slug": "usa.ncaa.m.1", "path": "soccer/usa.ncaa.m.1", "sport": "Soccer", "league": "NCAA Men's Soccer", "gender": "mens"},
    {"slug": "ufc", "path": "mma/ufc", "sport": "MMA", "league": "UFC", "gender": "mixed"},
]

LEAGUE_BY_SLUG = {l["slug"]: l for l in LEAGUE_DEFS}

STATE_TIMEZONES: dict[str, str] = {
    "ME": "America/New_York", "NH": "America/New_York", "VT": "America/New_York", "MA": "America/New_York",
    "RI": "America/New_York", "CT": "America/New_York", "NY": "America/New_York", "NJ": "America/New_York",
    "PA": "America/New_York", "DE": "America/New_York", "MD": "America/New_York", "DC": "America/New_York",
    "VA": "America/New_York", "WV": "America/New_York", "NC": "America/New_York", "SC": "America/New_York",
    "GA": "America/New_York", "FL": "America/New_York", "OH": "America/New_York", "MI": "America/New_York",
    "IN": "America/Indiana/Indianapolis", "KY": "America/New_York",
    "AL": "America/Chicago", "MS": "America/Chicago", "TN": "America/Chicago", "IL": "America/Chicago",
    "WI": "America/Chicago", "MN": "America/Chicago", "IA": "America/Chicago", "MO": "America/Chicago",
    "AR": "America/Chicago", "LA": "America/Chicago", "ND": "America/Chicago", "SD": "America/Chicago",
    "NE": "America/Chicago", "KS": "America/Chicago", "OK": "America/Chicago", "TX": "America/Chicago",
    "MT": "America/Denver", "WY": "America/Denver", "CO": "America/Denver", "NM": "America/Denver",
    "UT": "America/Denver", "ID": "America/Denver", "AZ": "America/Phoenix",
    "WA": "America/Los_Angeles", "OR": "America/Los_Angeles", "CA": "America/Los_Angeles", "NV": "America/Los_Angeles",
    "AK": "America/Anchorage", "HI": "Pacific/Honolulu",
}


def infer_timezone(state: str | None) -> str:
    if not state:
        return "America/New_York"
    return STATE_TIMEZONES.get(state.strip().upper(), "America/New_York")


def _parse_espn_status(status_obj: dict[str, Any] | None) -> EventStatus:
    st = (status_obj or {}).get("type", {})
    name = (st.get("name") or "").upper()
    if "FINAL" in name:
        return EventStatus.FINAL
    if "IN_PROGRESS" in name or "HALFTIME" in name or "END_PERIOD" in name:
        return EventStatus.IN_PROGRESS
    if "POSTPONED" in name:
        return EventStatus.POSTPONED
    if "CANCELED" in name or "CANCELLED" in name:
        return EventStatus.CANCELED
    if "DELAYED" in name:
        return EventStatus.RESCHEDULED
    if "TBD" in name:
        return EventStatus.TBD
    return EventStatus.SCHEDULED


def _parse_espn_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _extract_vivid_mapping(event: CanonicalEvent, tickets_list: list[dict[str, Any]] | None) -> MarketplaceEvent | None:
    """Validate and select the best matching Vivid Seats entry from ESPN's competitions[0].tickets."""
    if not tickets_list:
        return None
    best_mapping: MarketplaceEvent | None = None
    best_score = 0.0

    for item in tickets_list:
        links = item.get("links") or []
        ev_url = None
        for lnk in links:
            href = lnk.get("href") if isinstance(lnk, dict) else None
            if href and "vividseats.com" in href and "/production/" in href:
                ev_url = strip_affiliate_query(href, {"wsUser"})
                break
        if not ev_url:
            continue
        m_id = re.search(r"/production/(\d+)", ev_url)
        prod_id = str(item.get("id") or (m_id.group(1) if m_id else ""))
        if not prod_id:
            continue

        desc = item.get("description") or ""
        # Reject parking passes or non-tickets
        if is_non_ticket_item(desc) or is_non_ticket_item(ev_url):
            continue

        # Validate venue slug against canonical home team / venue to avoid flex/reverse duplicates
        # (e.g., ESPN NFL Steelers @ Titans had a second entry pointing to Acrisure Stadium in Pittsburgh!)
        url_lower = ev_url.lower()
        venue_slug = normalize_text(event.venue)
        city_slug = normalize_text(event.city)
        home_norm = normalize_text(event.home_team)
        reasons = ["espn official vividseats production link"]
        conf = 0.88

        # Check URL path for city/venue consistency when multiple ticket entries exist
        url_parts = url_lower.split("/production/")[0]
        venue_words = [w for w in venue_slug.split() if len(w) >= 4 and w not in {"stadium", "arena", "center", "field", "coliseum", "park"}]
        home_words = [w for w in home_norm.split() if len(w) >= 4]
        if venue_words and any(w in url_parts for w in venue_words):
            conf += 0.08
            reasons.append("venue matched URL")
        elif city_slug and city_slug.replace(" ", "-") in url_parts:
            conf += 0.04
            reasons.append("city matched URL")
        elif len(tickets_list) > 1 and home_words and not any(w in url_parts for w in home_words):
            # Likely a wrong reverse/flex entry — skip!
            continue

        if desc:
            ev_eval = match_candidate_event(event, desc, min_confidence=0.65)
            if not ev_eval.accepted:
                continue
            conf = max(conf, ev_eval.confidence)
            reasons.extend(ev_eval.reasons)

        conf = min(0.99, round(conf, 3))
        starting_cents = dollars_to_cents(item.get("startingPrice"))
        if starting_cents is None and item.get("summary"):
            m_price = re.search(r"\$([0-9,]+(?:\.\d{1,2})?)", item["summary"])
            if m_price:
                starting_cents = dollars_to_cents(m_price.group(1))
        max_cents = dollars_to_cents(item.get("maxPrice"))

        cand = MarketplaceEvent(
            marketplace="vividseats",
            external_event_id=prod_id,
            event_title=desc or event.name,
            event_date_utc=event.start_time_utc,
            venue_name=event.venue,
            city=event.city,
            state=event.state,
            event_url=ev_url,
            matching_confidence=conf,
            match_reasons=reasons,
            raw_ticket_count=int(item["numberAvailable"]) if item.get("numberAvailable") is not None else None,
            raw_listing_count=int(item["totalPostings"]) if item.get("totalPostings") is not None else None,
            raw_starting_price_cents=starting_cents,
            raw_max_price_cents=max_cents,
        )
        # Prefer higher confidence, then higher availability if tied
        score_tuple = conf + (0.01 if cand.raw_ticket_count else 0.0)
        if score_tuple > best_score:
            best_score = score_tuple
            best_mapping = cand
    return best_mapping


def parse_espn_event(raw: dict[str, Any], league_def: dict[str, str]) -> CanonicalEvent | None:
    event_id = str(raw.get("id") or "")
    if not event_id:
        return None
    dt_utc = _parse_espn_datetime(raw.get("date"))
    if not dt_utc:
        return None
    comps = raw.get("competitions") or []
    comp = comps[0] if comps else {}
    competitors = comp.get("competitors") or []

    home_name = away_name = ""
    home_abbr = away_abbr = home_id = away_id = None
    for c in competitors:
        team = c.get("team") or c.get("athlete") or {}
        t_name = team.get("displayName") or team.get("name") or ""
        t_abbr = team.get("abbreviation")
        t_id = str(team.get("id") or "") or None
        if c.get("homeAway") == "home":
            home_name, home_abbr, home_id = t_name, t_abbr, t_id
        elif c.get("homeAway") == "away":
            away_name, away_abbr, away_id = t_name, t_abbr, t_id

    if not home_name and not away_name:
        # UFC or non-home/away event
        ev_name = raw.get("name") or raw.get("shortName") or "Sporting Event"
        home_name = ev_name
        away_name = ""
    elif not home_name or not away_name:
        return None

    venue_obj = comp.get("venue") or {}
    addr = venue_obj.get("address") or {}
    venue_name = venue_obj.get("fullName") or venue_obj.get("name") or "TBD"
    city = addr.get("city")
    state = addr.get("state")
    country = addr.get("country") or "US"
    tz_name = infer_timezone(state)
    try:
        local_dt = dt_utc.astimezone(ZoneInfo(tz_name))
    except Exception:
        local_dt = dt_utc.astimezone(ZoneInfo("America/New_York"))

    season_type = (raw.get("season") or {}).get("type")
    postseason = season_type == 3

    canonical_id = f"espn_{league_def['slug']}_{event_id}"
    ev = CanonicalEvent(
        id=canonical_id,
        name=raw.get("name") or (f"{away_name} at {home_name}" if away_name else home_name),
        short_name=raw.get("shortName"),
        sport=league_def["sport"],
        league=league_def["league"],
        league_slug=league_def["slug"],
        gender=GenderCategory(league_def["gender"]),
        home_team=home_name,
        away_team=away_name,
        home_team_abbr=home_abbr,
        away_team_abbr=away_abbr,
        home_team_id=home_id,
        away_team_id=away_id,
        start_time_utc=dt_utc,
        local_timezone=tz_name,
        local_date_display=local_dt.strftime("%a, %b %-d, %Y"),
        local_time_display=local_dt.strftime("%-I:%M %p %Z"),
        venue=venue_name,
        city=city,
        state=state,
        country=country,
        neutral_site=bool(comp.get("neutralSite")),
        postseason=postseason,
        status=_parse_espn_status(comp.get("status") or raw.get("status")),
        source="espn",
        source_event_id=event_id,
    )
    vs_mapping = _extract_vivid_mapping(ev, comp.get("tickets"))
    if vs_mapping:
        ev.marketplace_mappings["vividseats"] = vs_mapping
    return ev


class EspnClient:
    def __init__(self, db: LocalDatabase | None = None) -> None:
        self.db = db or get_db()
        self._sem = asyncio.Semaphore(8)

    async def _get_json(self, url: str, ttl_sec: int, category: str) -> tuple[dict[str, Any] | None, bool]:
        cached, is_stale, _ = self.db.cache_get(url)
        if cached is not None and not is_stale:
            return cached, True
        async with self._sem:
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(settings.request_timeout_sec),
                    headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
                ) as client:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        logger.warning("ESPN HTTP %s for %s", resp.status_code, url)
                        return None, False
                    data = resp.json()
                    self.db.cache_set(url, data, ttl_sec=ttl_sec, category=category)
                    return data, False
            except Exception as exc:
                logger.warning("ESPN request failed for %s: %s", url, exc)
                # Return stale cache if available
                stale_val, _, _ = self.db.cache_get(url, allow_stale=True)
                return stale_val, stale_val is not None

    async def get_league_teams(self, league_slug: str) -> list[dict[str, Any]]:
        ldef = LEAGUE_BY_SLUG.get(league_slug)
        if not ldef or league_slug == "ufc":
            return []
        url = f"{ESPN_BASE}/{ldef['path']}/teams?limit=500"
        data, _ = await self._get_json(url, ttl_sec=settings.team_directory_cache_ttl_sec, category="teams")
        if not data:
            return []
        teams: list[dict[str, Any]] = []
        for sport_item in data.get("sports", []):
            for lg_item in sport_item.get("leagues", []):
                for t_wrap in lg_item.get("teams", []):
                    t = t_wrap.get("team") or {}
                    if t.get("id") and t.get("displayName"):
                        teams.append({
                            "id": str(t["id"]),
                            "displayName": t["displayName"],
                            "shortDisplayName": t.get("shortDisplayName") or "",
                            "location": t.get("location") or "",
                            "name": t.get("name") or "",
                            "abbreviation": t.get("abbreviation") or "",
                            "slug": t.get("slug") or "",
                            "league_slug": league_slug,
                        })
        return teams

    async def get_team_schedule(self, league_slug: str, team_id: str) -> list[CanonicalEvent]:
        ldef = LEAGUE_BY_SLUG.get(league_slug)
        if not ldef:
            return []
        url = f"{ESPN_BASE}/{ldef['path']}/teams/{team_id}/schedule"
        data, _ = await self._get_json(url, ttl_sec=settings.event_search_cache_ttl_sec, category="schedule")
        if not data:
            return []
        now_cutoff = datetime.now(timezone.utc) - timedelta(hours=4)
        events: list[CanonicalEvent] = []
        for raw in data.get("events", []):
            ev = parse_espn_event(raw, ldef)
            if not ev:
                continue
            if ev.status == EventStatus.FINAL or ev.start_time_utc < now_cutoff:
                continue
            events.append(ev)
        return events

    async def get_scoreboard(self, league_slug: str, target_date: date | None = None) -> list[CanonicalEvent]:
        ldef = LEAGUE_BY_SLUG.get(league_slug)
        if not ldef:
            return []
        qs = f"?dates={target_date.strftime('%Y%m%d')}" if target_date else ""
        url = f"{ESPN_BASE}/{ldef['path']}/scoreboard{qs}"
        data, _ = await self._get_json(url, ttl_sec=settings.event_search_cache_ttl_sec, category="scoreboard")
        if not data:
            return []
        now_cutoff = datetime.now(timezone.utc) - timedelta(hours=4)
        events: list[CanonicalEvent] = []
        for raw in data.get("events", []):
            ev = parse_espn_event(raw, ldef)
            if not ev:
                continue
            if ev.status == EventStatus.FINAL or ev.start_time_utc < now_cutoff:
                continue
            events.append(ev)
        return events

    async def get_featured_events(self, limit: int = 8) -> list[CanonicalEvent]:
        """Fetch real upcoming games with verified ticket data across major leagues."""
        today = datetime.now(ZoneInfo("America/New_York")).date()
        targets = [
            ("nba", today + timedelta(days=1)),
            ("nba", today + timedelta(days=4)),
            ("nhl", today + timedelta(days=2)),
            ("nhl", today + timedelta(days=4)),
            ("nfl", today + timedelta(days=5)),
            ("mens-college-basketball", today + timedelta(days=1)),
            ("mens-college-basketball", today + timedelta(days=4)),
        ]
        coros = [self.get_scoreboard(slug, d) for slug, d in targets]
        batches = await asyncio.gather(*coros, return_exceptions=True)

        seen: set[str] = set()
        with_tickets: list[CanonicalEvent] = []
        others: list[CanonicalEvent] = []
        for b in batches:
            if not isinstance(b, list):
                continue
            for ev in b:
                if ev.id in seen:
                    continue
                seen.add(ev.id)
                if "vividseats" in ev.marketplace_mappings:
                    with_tickets.append(ev)
                else:
                    others.append(ev)

        # Diversify across leagues
        picked: list[CanonicalEvent] = []
        league_counts: dict[str, int] = {}
        for pool in (with_tickets, others):
            pool.sort(key=lambda e: e.start_time_utc)
            for ev in pool:
                if len(picked) >= limit:
                    break
                if league_counts.get(ev.league_slug, 0) >= 2:
                    continue
                picked.append(ev)
                league_counts[ev.league_slug] = league_counts.get(ev.league_slug, 0) + 1
                self.db.save_canonical_event(ev)
        return picked

    def _find_matching_teams(self, teams: list[dict[str, Any]], query_team: str) -> list[tuple[float, dict[str, Any]]]:
        nq = normalize_text(query_team)
        if not nq:
            return []
        q_tokens = expand_team_tokens(nq)
        scored: list[tuple[float, dict[str, Any]]] = []
        for t in teams:
            disp = t["displayName"]
            loc = t["location"]
            nick = t["name"]
            abbr = (t["abbreviation"] or "").lower()
            s = 0.0
            if nq == abbr and len(nq) >= 2:
                s = 0.90
            else:
                s = max(
                    team_similarity(disp, query_team),
                    team_similarity(loc, query_team) * 0.95 if loc else 0.0,
                    team_similarity(nick, query_team) * 0.96 if nick else 0.0,
                )
            # Direct canonical alias match boost
            t_tokens = expand_team_tokens(disp)
            if q_tokens & t_tokens:
                for tok in q_tokens & t_tokens:
                    if " " in tok:
                        s = max(s, 0.98)
            if s >= 0.78:
                scored.append((s, t))
        scored.sort(key=lambda x: (-x[0], len(x[1]["displayName"])))
        return scored[:3]

    async def search_events(self, raw_query: str, limit: int = 20) -> tuple[list[CanonicalEvent], ParsedQuery, bool]:
        pq = parse_search_query(raw_query)
        target_leagues = pq.leagues if pq.leagues else [
            "mens-college-basketball", "nba", "nhl", "nfl", "college-football",
            "womens-college-basketball", "mlb", "wnba", "usa.1", "ufc",
        ]

        # Enforce gender filter on league selection
        if pq.gender == GenderCategory.MENS:
            target_leagues = [l for l in target_leagues if LEAGUE_BY_SLUG[l]["gender"] != "womens"]
        elif pq.gender == GenderCategory.WOMENS:
            target_leagues = [l for l in target_leagues if LEAGUE_BY_SLUG[l]["gender"] != "mens"]

        # 1. Load team directories in parallel for target leagues
        team_dirs = await asyncio.gather(*[self.get_league_teams(slug) for slug in target_leagues], return_exceptions=True)

        # 2. Resolve best matching team schedules
        schedule_jobs: list[tuple[str, str, float]] = []
        seen_team_keys: set[tuple[str, str]] = set()
        for slug, tlist in zip(target_leagues, team_dirs):
            if not isinstance(tlist, list) or not tlist:
                continue
            for q_team in pq.teams:
                matches = self._find_matching_teams(tlist, q_team)
                for score, t in matches[:2]:
                    key = (slug, t["id"])
                    if key not in seen_team_keys:
                        seen_team_keys.add(key)
                        schedule_jobs.append((slug, t["id"], score))

        # Cap schedule fetches for fast latency
        schedule_jobs.sort(key=lambda x: -x[2])
        schedule_jobs = schedule_jobs[:8]

        # 3. Also fetch scoreboards for UFC / city queries / date queries / fallback
        scoreboard_coros = []
        today = datetime.now(ZoneInfo("America/New_York")).date()
        if "ufc" in target_leagues or pq.city or not schedule_jobs:
            sb_leagues = ["ufc"] if "ufc" in target_leagues else target_leagues[:6]
            target_dates = [today, today + timedelta(days=1), today + timedelta(days=2)]
            if pq.date_start and pq.date_end and (pq.date_end - pq.date_start).days <= 3:
                target_dates = [pq.date_start + timedelta(days=i) for i in range((pq.date_end - pq.date_start).days + 1)]
            for sl in sb_leagues:
                for d in target_dates[:3]:
                    scoreboard_coros.append(self.get_scoreboard(sl, d))

        results = await asyncio.gather(
            *[self.get_team_schedule(slug, tid) for slug, tid, _ in schedule_jobs],
            *scoreboard_coros,
            return_exceptions=True,
        )

        # 4. Deduplicate & score events against parsed query
        by_id: dict[str, CanonicalEvent] = {}
        for batch in results:
            if not isinstance(batch, list):
                continue
            for ev in batch:
                by_id[ev.id] = ev

        scored_events: list[tuple[float, CanonicalEvent]] = []
        for ev in by_id.values():
            # Apply date range filter
            try:
                local_date = ev.start_time_utc.astimezone(ZoneInfo(ev.local_timezone)).date()
            except Exception:
                local_date = ev.start_time_utc.date()
            if pq.date_start and local_date < pq.date_start:
                continue
            if pq.date_end and local_date > pq.date_end:
                continue

            # Apply city filter
            if pq.city and ev.city:
                if fuzz.partial_ratio(normalize_text(pq.city), normalize_text(ev.city)) < 80:
                    continue

            # Compute relevance score
            score = 0.0
            if pq.teams:
                matched_count = 0
                for qt in pq.teams:
                    s_home = team_similarity(ev.home_team, qt)
                    s_away = team_similarity(ev.away_team, qt)
                    best = max(s_home, s_away)
                    if best >= 0.72:
                        matched_count += 1
                        score += best * 100.0
                        if pq.home_only and s_home >= 0.72:
                            score += 25.0
                        elif pq.home_only and s_home < 0.72:
                            score -= 80.0
                        if pq.away_only and s_away >= 0.72:
                            score += 25.0
                if len(pq.teams) >= 2 and matched_count < 2:
                    # Strictly filter out single-team noise when user asked for "A vs B"!
                    continue
                if matched_count == 0:
                    continue
                if pq.home_only and matched_count == 1 and max(team_similarity(ev.home_team, qt) for qt in pq.teams) < 0.72:
                    continue
            else:
                full = normalize_text(f"{ev.name} {ev.league} {ev.venue} {ev.city or ''}")
                sim = fuzz.token_set_ratio(pq.normalized, full)
                if pq.keywords and sim < 55:
                    continue
                score += sim

            # League preference boost
            if pq.leagues and ev.league_slug in pq.leagues:
                idx = pq.leagues.index(ev.league_slug)
                score += max(5.0, 20.0 - idx * 4.0)
            # Mild boost for games that have live ticket feeds attached
            if "vividseats" in ev.marketplace_mappings:
                score += 8.0
            # Prefer men's slightly over women's when gender is unspecified (matching common sports search default while keeping both visible!)
            if pq.gender == GenderCategory.UNKNOWN and ev.gender == GenderCategory.WOMENS:
                score -= 10.0

            scored_events.append((score, ev))

        # Sort: highest relevance score (bucketed by 15 pts), then earliest upcoming game!
        scored_events.sort(key=lambda pair: (-round(pair[0] / 15.0), pair[1].start_time_utc))
        out = [ev for _, ev in scored_events[:limit]]
        for ev in out:
            self.db.save_canonical_event(ev)
        return out, pq, False


_espn_client: EspnClient | None = None


def get_espn_client() -> EspnClient:
    global _espn_client
    if _espn_client is None:
        _espn_client = EspnClient()
    return _espn_client
