from datetime import date, datetime, timezone

from app.models import (
    CanonicalEvent,
    ComparisonResult,
    FeeInclusionStatus,
    GenderCategory,
    MarketplaceSearchResult,
    MarketplaceStatus,
    PriceSummary,
    PriceVerificationStatus,
    SearchProgressState,
)
from app.normalizer import (
    compute_fee_delta_cents,
    dollars_to_cents,
    extract_restrictions,
    is_non_ticket_item,
    match_candidate_event,
    parse_search_query,
    recompute_comparison_summary,
    team_similarity,
)


def _sample_purdue_mbb() -> CanonicalEvent:
    return CanonicalEvent(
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
        venue="Mackey Arena",
        city="West Lafayette",
        state="IN",
    )


def test_dollars_to_cents_and_fee_delta():
    assert dollars_to_cents(62) == 6200
    assert dollars_to_cents("43.88") == 4388
    assert dollars_to_cents("$1,250.5") == 125050
    assert dollars_to_cents(None) is None
    assert dollars_to_cents(-5) is None
    assert dollars_to_cents("bad") is None
    # Never treat unknown fees as 0
    assert compute_fee_delta_cents(6200, None) is None
    assert compute_fee_delta_cents(None, 4388) is None
    assert compute_fee_delta_cents(6200, 4388) == 1812
    assert compute_fee_delta_cents(9000, 14820) is None


def test_non_ticket_exclusion_and_restrictions():
    assert is_non_ticket_item("Purdue Parking Pass - Mackey Lot") is True
    assert is_non_ticket_item("Lexus Club Pass (No Admission)") is True
    assert is_non_ticket_item("Hospitality Upgrade Only") is True
    assert is_non_ticket_item("2026-27 Season Tickets") is True
    assert is_non_ticket_item("Multi-Game Mini-Plan") is True
    assert is_non_ticket_item("Tailgate Pass Only") is True
    assert is_non_ticket_item("Lower Level 4") is False
    assert is_non_ticket_item("USC Trojans at Purdue Boilermakers") is False

    assert "Restricted view" in extract_restrictions("Section 210 (Obstructed View)")
    assert "Standing room only" in extract_restrictions("SRO Upper Deck")
    assert "Student only" in extract_restrictions("Student Section - ID Required")
    assert "General admission" in extract_restrictions("General Admission Lawn")


def test_campus_and_state_guards():
    # Must NOT confuse Purdue with Purdue Fort Wayne or Ohio with Ohio State!
    assert team_similarity("Purdue Boilermakers", "Purdue Fort Wayne Mastodons") < 0.5
    assert team_similarity("Ohio State Buckeyes", "Ohio Bobcats") < 0.5
    assert team_similarity("Michigan Wolverines", "Michigan State Spartans") < 0.5
    # Aliases match cleanly
    assert team_similarity("Los Angeles Lakers", "Lakers") >= 0.9
    assert team_similarity("Indianapolis Colts", "Colts") >= 0.9
    assert team_similarity("Purdue Boilermakers", "Purdue") >= 0.9


def test_event_matching_scenarios():
    ev = _sample_purdue_mbb()

    # Exact match with city prefix and reversed wording
    m_ok = match_candidate_event(
        ev,
        "West Lafayette IN - Purdue Boilermakers vs. USC Trojans Mens Basketball",
        candidate_start="2026-12-30T18:00:00-05:00[America/New_York]",
        candidate_venue="Mackey Arena",
        candidate_city="West Lafayette",
    )
    assert m_ok.accepted is True
    assert m_ok.confidence >= 0.85

    # Reject Women's game vs Men's canonical!
    m_gender = match_candidate_event(
        ev,
        "USC Trojans at Purdue Boilermakers Womens Basketball",
        candidate_start="2026-12-30T18:00:00",
        candidate_venue="Mackey Arena",
    )
    assert m_gender.accepted is False

    # Reject Parking pass!
    m_park = match_candidate_event(
        ev,
        "PARKING - USC Trojans at Purdue Boilermakers",
        candidate_start="2026-12-30T18:00:00",
        candidate_venue="Mackey Arena",
    )
    assert m_park.accepted is False

    # Reject Purdue Fort Wayne!
    m_pfw = match_candidate_event(
        ev,
        "USC Trojans at Purdue Fort Wayne Mastodons",
        candidate_start="2026-12-30T18:00:00",
        candidate_venue="Mackey Arena",
    )
    assert m_pfw.accepted is False

    # Reject different date (e.g. rematch or doubleheader on next day)
    m_date = match_candidate_event(
        ev,
        "USC Trojans at Purdue Boilermakers",
        candidate_start="2026-12-31T18:00:00-05:00",
        candidate_venue="Mackey Arena",
    )
    assert m_date.accepted is False

    # Reject wrong venue (e.g. NFL flex/reverse duplicate)
    m_venue = match_candidate_event(
        ev,
        "USC Trojans at Purdue Boilermakers",
        candidate_start="2026-12-30T18:00:00-05:00",
        candidate_venue="Galen Center",
        candidate_city="Los Angeles",
    )
    assert m_venue.confidence < 0.80


def test_timezone_rollover_date_match():
    # Game starts 7:30 PM PST on Dec 29, which is Dec 30 03:30 UTC!
    lakers = CanonicalEvent(
        id="espn_nba_99",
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
    )
    # Candidate uses naive local date/time Dec 29 7:30 PM
    m = match_candidate_event(
        lakers,
        "Los Angeles Lakers vs. Houston Rockets",
        candidate_start="2026-12-29T19:30:00",
        candidate_venue="Crypto.com Arena",
    )
    assert m.accepted is True
    assert m.confidence >= 0.88


def test_natural_language_query_parsing():
    ref = date(2026, 12, 29)
    p1 = parse_search_query("Purdue vs Indiana basketball", today=ref)
    assert len(p1.teams) == 2
    assert "mens-college-basketball" in p1.leagues

    p2 = parse_search_query("Pacers home games in January", today=ref)
    assert p2.home_only is True
    assert p2.date_start == date(2027, 1, 1)
    assert p2.date_end == date(2027, 1, 31)

    p3 = parse_search_query("UFC events near Columbus", today=ref)
    assert "ufc" in p3.leagues
    assert p3.city == "columbus"

    p4 = parse_search_query("Ohio State football", today=ref)
    assert p4.leagues[0] == "college-football"


def test_comparable_ranking_never_ranks_prefee_above_all_in():
    ev = _sample_purdue_mbb()
    pre_fee = MarketplaceSearchResult(
        marketplace="cheap_prefee",
        marketplace_name="PreFeeSite",
        canonical_event_id=ev.id,
        requested_quantity=2,
        progress_state=SearchProgressState.COMPLETED,
        status=MarketplaceStatus.EVENT_STARTING_PRICES,
        status_message="Base price before fees",
        is_comparable=False,
        advertised_starting_price=PriceSummary(
            price_per_ticket_cents=3000,
            fee_inclusion_status=FeeInclusionStatus.BASE_BEFORE_FEES,
            price_verification_status=PriceVerificationStatus.PRICE_BEFORE_MANDATORY_FEES,
        ),
        price_verification_status=PriceVerificationStatus.PRICE_BEFORE_MANDATORY_FEES,
    )
    all_in = MarketplaceSearchResult(
        marketplace="tickpick",
        marketplace_name="TickPick",
        canonical_event_id=ev.id,
        requested_quantity=2,
        progress_state=SearchProgressState.COMPLETED,
        status=MarketplaceStatus.EVENT_STARTING_PRICES,
        status_message="All-in price",
        is_comparable=True,
        advertised_starting_price=PriceSummary(
            price_per_ticket_cents=3500,
            fee_inclusion_status=FeeInclusionStatus.ALL_IN_TAXES_UNKNOWN,
            price_verification_status=PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
        ),
        price_verification_status=PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
    )
    comp = ComparisonResult(search_id="s1", canonical_event=ev, requested_quantity=2, results=[pre_fee, all_in])
    recompute_comparison_summary(comp)

    # Cheapest COMPARABLE must be $35 all-in TickPick, NOT $30 pre-fee!
    assert comp.cheapest_comparable_marketplace == "tickpick"
    assert comp.cheapest_comparable_price_cents == 3500
    assert comp.cheapest_comparable_total_cents == 7000
    # Lowest advertised separately reports $30 pre-fee!
    assert comp.lowest_advertised_marketplace == "cheap_prefee"
    assert comp.lowest_advertised_price_cents == 3000
    assert comp.lowest_advertised_fee_status == FeeInclusionStatus.BASE_BEFORE_FEES
    assert comp.comparable_count == 1
    assert comp.non_comparable_price_count == 1
