import json
import time
from datetime import datetime, timezone

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.db import LocalDatabase
from app.main import app
from app.marketplaces.gametime import parse_gametime_sitemap
from app.marketplaces.official_apis import SeatGeekAdapter
from app.marketplaces.tickpick import extract_tickpick_performer_urls, parse_tickpick_jsonld_events
from app.marketplaces.ticketsmarter import parse_ticketsmarter_jsonld
from app.marketplaces.vividseats import VividSeatsAdapter, parse_vividseats_ssr
from app.models import (
    CanonicalEvent,
    FeeInclusionStatus,
    GenderCategory,
    MarketplaceEvent,
    MarketplaceStatus,
    PriceVerificationStatus,
)
from app.security import redact_secrets, strip_affiliate_query, validate_marketplace_url


def test_security_helpers():
    assert validate_marketplace_url("https://www.tickpick.com/buy-foo/123/") == "https://www.tickpick.com/buy-foo/123/"
    assert validate_marketplace_url("javascript:alert(1)") is None
    assert validate_marketplace_url("http://www.tickpick.com/") is None
    assert validate_marketplace_url("https://evil.example.com/phish") is None
    assert validate_marketplace_url("https://127.0.0.1/admin") is None
    assert strip_affiliate_query("https://www.vividseats.com/foo/production/123?wsUser=717&keep=1") == "https://www.vividseats.com/foo/production/123?keep=1"
    assert "[REDACTED]" in redact_secrets("GET /events?apikey=SUPERSECRET123&size=1")


def test_sqlite_cache_ttl(tmp_path):
    db = LocalDatabase(str(tmp_path / "test.db"))
    db.cache_set("k1", {"price": 42}, ttl_sec=10, category="price")
    val, stale, _ = db.cache_get("k1")
    assert val == {"price": 42} and stale is False

    # Force expiry
    db._conn.execute("UPDATE cache SET expires_at = ? WHERE key = ?", (time.time() - 5, "k1"))
    db._conn.commit()
    val2, stale2, _ = db.cache_get("k1", allow_stale=False)
    assert val2 is None and stale2 is True
    val3, stale3, _ = db.cache_get("k1", allow_stale=True)
    assert val3 == {"price": 42} and stale3 is True
    db.close()


def test_vividseats_non_admission_pass_regression(tmp_path):
    """Regression test for the real-world Rockets @ Lakers Lexus Club Pass (No Admission) bug."""
    db = LocalDatabase(str(tmp_path / "vs.db"))
    ev = CanonicalEvent(
        id="espn_nba_lakers_test",
        name="Houston Rockets at Los Angeles Lakers",
        sport="Basketball",
        league="NBA",
        league_slug="nba",
        gender=GenderCategory.MENS,
        home_team="Los Angeles Lakers",
        away_team="Houston Rockets",
        start_time_utc=datetime(2026, 12, 30, 3, 30, tzinfo=timezone.utc),
        local_timezone="America/Los_Angeles",
        venue="crypto.com Arena",
        city="Los Angeles",
        state="CA",
        marketplace_mappings={
            "vividseats": MarketplaceEvent(
                marketplace="vividseats",
                external_event_id="99999",
                event_title="Houston Rockets at Los Angeles Lakers",
                venue_name="crypto.com Arena",
                city="Los Angeles",
                event_url="https://www.vividseats.com/lakers/production/99999",
                matching_confidence=0.95,
            )
        },
    )
    fake_nd = {
        "props": {
            "pageProps": {
                "priceUpdatedAt": "2026-12-30T02:12:50Z",
                "initialProductionDetailsData": {
                    "data": {
                        "id": 99999,
                        "name": "Houston Rockets at Los Angeles Lakers",
                        "utcDate": "2026-12-30T03:30:00Z",
                        "minPrice": 148.2,
                        "minAipPrice": 90,
                        "maxPrice": 2000,
                        "maxAipPrice": 2700,
                        "showAip": True,
                        "ticketCount": 160,
                        "listingCount": 50,
                        "venue": {"name": "crypto.com Arena", "city": "Los Angeles"},
                    }
                },
                "initialTopDealListingsData": {
                    "data": {
                        "topDeals": [
                            {"section": "Lexus Club Pass (No Admission)", "row": "PASS", "price": "92.00", "score": 9.8},
                            {"section": "Middle Level 207", "row": "12", "price": "286.00", "score": 9.5},
                        ]
                    }
                },
            }
        }
    }
    html = f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(fake_nd)}</script></html>'
    assert parse_vividseats_ssr(html) is not None

    meta = {
        "id": "vividseats",
        "name": "Vivid Seats",
        "tier": 1,
        "websiteUrl": "https://www.vividseats.com",
        "defaultStatus": "event_starting_prices",
        "capabilities": {"eventDiscovery": True, "eventLevelPricing": True, "mandatoryFeeInclusion": True},
    }
    adapter = VividSeatsAdapter(meta, db=db)

    async def _run():
        with respx.mock:
            respx.get("https://www.vividseats.com/lakers/production/99999").mock(return_value=httpx.Response(200, text=html))
            res = await adapter.search_event_price(ev, quantity=2)
            assert res.is_comparable is False
            assert res.price_verification_status == PriceVerificationStatus.PRICE_BEFORE_MANDATORY_FEES
            assert res.advertised_starting_price is not None
            assert res.advertised_starting_price.price_per_ticket_cents == 14820
            assert res.advertised_starting_price.estimated_total_cents is None
            # The Lexus Club Pass must be filtered out of eligible_listings!
            assert len(res.eligible_listings) == 1
            assert res.eligible_listings[0].section == "Middle Level 207"

    import asyncio

    asyncio.run(_run())
    db.close()


def test_tickpick_gender_and_jsonld_parsing():
    ev = CanonicalEvent(
        id="espn_mbb_1",
        name="USC Trojans at Purdue Boilermakers",
        sport="Basketball",
        league="NCAA Men's Basketball",
        league_slug="mens-college-basketball",
        gender=GenderCategory.MENS,
        home_team="Purdue Boilermakers",
        away_team="USC Trojans",
        start_time_utc=datetime(2026, 12, 30, 23, 0, tzinfo=timezone.utc),
        local_timezone="America/Indiana/Indianapolis",
    )
    search_html = '''
    <a href="/ncaa-basketball/purdue-boilermakers-womens-basketball-tickets/">Women</a>
    <a href="/ncaa-basketball/purdue-boilermakers-basketball-tickets/">Men</a>
    '''
    urls = extract_tickpick_performer_urls(search_html, ev)
    assert urls == ["https://www.tickpick.com/ncaa-basketball/purdue-boilermakers-basketball-tickets/"]

    perf_html = '''
    <script type="application/ld+json">
    {"@type":"SportsEvent","name":"Purdue Boilermakers vs. USC Trojans","startDate":"2026-12-30T18:00:00",
     "location":{"name":"Mackey Arena","address":{"addressLocality":"West Lafayette","addressRegion":"IN"}},
     "offers":{"lowPrice":61,"highPrice":814,"url":"https://www.tickpick.com/buy-purdue/8269462/","availability":"https://schema.org/InStock"}}
    </script>
    '''
    parsed = parse_tickpick_jsonld_events(perf_html)
    assert len(parsed) == 1
    assert parsed[0]["lowPrice"] == 61


def test_ticketsmarter_excludes_parking():
    html = '''
    <script type="application/ld+json">
    [
      {"@type":"SportsEvent","name":"PARKING - Colts vs Browns","startDate":"2027-01-03T13:00","offers":{"lowPrice":"15.00"}},
      {"@type":"SportsEvent","name":"Cleveland OH - Indianapolis Colts at Cleveland Browns","startDate":"2027-01-03T13:00",
       "location":{"name":"Huntington Bank Field"},"offers":{"lowPrice":"28.83","url":"https://www.ticketsmarter.com/e/colts/3285847"}}
    ]
    </script>
    '''
    parsed = parse_ticketsmarter_jsonld(html)
    assert len(parsed) == 1
    assert parsed[0]["lowPrice"] == "28.83"


def test_gametime_sitemap_skips_listings():
    xml = '''
    <urlset>
      <url><loc>https://gametime.co/nba-basketball/bucks-at-lakers-tickets/1-17-2027-los-angeles-ca-crypto-com-arena/events/6a7e5df6a36677c597d030b8</loc></url>
      <url><loc>https://gametime.co/nba-basketball/bucks-at-lakers-tickets/1-17-2027-los-angeles-ca-crypto-com-arena/listings/abc123</loc></url>
      <url><loc>https://gametime.co/nba-basketball/lakers-parking-tickets/1-17-2027-los-angeles-ca-crypto-com-arena/events/deadbeef</loc></url>
    </urlset>
    '''
    entries = parse_gametime_sitemap(xml)
    assert len(entries) == 1
    assert entries[0]["date"] == "2027-01-17"


@pytest.mark.asyncio
async def test_seatgeek_adapter_handles_missing_creds(tmp_path):
    db = LocalDatabase(str(tmp_path / "sg.db"))
    meta = {
        "id": "seatgeek",
        "name": "SeatGeek",
        "tier": 1,
        "websiteUrl": "https://seatgeek.com",
        "defaultStatus": "credentials_required",
        "envVars": ["SEATGEEK_CLIENT_ID"],
        "capabilities": {"eventDiscovery": True, "eventLevelPricing": True, "credentialRequired": True},
    }
    adapter = SeatGeekAdapter(meta, db=db)
    ev = CanonicalEvent(
        id="espn_1",
        name="Colts at Browns",
        sport="Football",
        league="NFL",
        league_slug="nfl",
        home_team="Cleveland Browns",
        away_team="Indianapolis Colts",
        start_time_utc=datetime(2027, 1, 3, 18, 0, tzinfo=timezone.utc),
    )
    res = await adapter.search_event_price(ev, quantity=2)
    assert res.status == MarketplaceStatus.CREDENTIALS_REQUIRED
    assert res.purchase_url is not None and "seatgeek.com" in res.purchase_url
    assert res.advertised_starting_price is None
    assert res.is_comparable is False
    db.close()


def test_api_endpoints_basic():
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["marketplacesTotal"] == 11

    m = client.get("/api/marketplaces")
    assert m.status_code == 200
    assert len(m.json()["marketplaces"]) == 11

    s = client.get("/api/marketplaces/status")
    assert s.status_code == 200
    assert len(s.json()) == 11

    bad = client.get("/api/events/nonexistent_id_xyz")
    assert bad.status_code == 404

    bad_cmp = client.post("/api/compare", json={"event_id": "nonexistent_id_xyz", "quantity": 2})
    assert bad_cmp.status_code == 404

    bad_qty = client.post("/api/compare", json={"event_id": "nonexistent_id_xyz", "quantity": 12})
    assert bad_qty.status_code == 422


@pytest.mark.asyncio
async def test_sse_payload_uses_camel_case():
    """Regression test: SSE events must serialize with by_alias=True (camelCase) to match REST responses."""
    from app.marketplaces.manager import MarketplaceManager
    ev = CanonicalEvent(
        id="espn_test_sse",
        name="Test A at Test B",
        sport="Basketball",
        league="NBA",
        league_slug="nba",
        home_team="Test B",
        away_team="Test A",
        start_time_utc=datetime(2027, 1, 10, 1, 0, tzinfo=timezone.utc),
    )
    mgr = MarketplaceManager()
    comp = await mgr.start_comparison(ev, quantity=2)
    events = []
    async for chunk in mgr.stream_comparison(comp.search_id):
        if chunk.startswith("event:"):
            events.append(chunk)
    assert len(events) >= 2
    snap_line = [l for l in events[0].splitlines() if l.startswith("data:")][0]
    snap_data = json.loads(snap_line[5:].strip())
    assert "searchId" in snap_data and "search_id" not in snap_data
    assert "marketplaceName" in snap_data["results"][0]
    assert "progressState" in snap_data["results"][0]
