from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_camel(s: str) -> str:
    parts = s.split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


class ApiModel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        use_enum_values=True,
    )


class EventStatus(str, Enum):
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    FINAL = "final"
    POSTPONED = "postponed"
    CANCELED = "canceled"
    RESCHEDULED = "rescheduled"
    TBD = "tbd"


class GenderCategory(str, Enum):
    MENS = "mens"
    WOMENS = "womens"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class FeeInclusionStatus(str, Enum):
    ALL_IN_WITH_TAXES = "all_in_with_taxes"
    ALL_IN_TAXES_UNKNOWN = "all_in_taxes_unknown"
    BASE_BEFORE_FEES = "base_before_fees"
    FEE_STATUS_UNKNOWN = "fee_status_unknown"
    UNAVAILABLE = "unavailable"


class PriceVerificationStatus(str, Enum):
    """Explicit pricing comparability categories (Section 10)."""

    VERIFIED_FINAL_PRICE = "verified_final_price"
    VERIFIED_ALL_IN_TAXES_UNKNOWN = "verified_all_in_taxes_unknown"
    ADVERTISED_STARTING_ALL_IN = "advertised_starting_all_in"
    PRICE_BEFORE_MANDATORY_FEES = "price_before_mandatory_fees"
    ESTIMATED_OR_UNVERIFIED = "estimated_or_unverified"
    PRICE_UNAVAILABLE = "price_unavailable"


class AvailabilityStatus(str, Enum):
    VERIFIED_ELIGIBLE = "verified_eligible"
    EVENT_INVENTORY_UNVERIFIED_QTY = "event_inventory_unverified_qty"
    IN_STOCK_UNVERIFIED_QTY = "in_stock_unverified_qty"
    SOLD_OUT = "sold_out"
    UNKNOWN = "unknown"


class AdjacencyStatus(str, Enum):
    ADJACENT_CONFIRMED = "adjacent_confirmed"
    NON_ADJACENT = "non_adjacent"
    SINGLE_TICKET = "single_ticket"
    UNKNOWN = "unknown"


class MarketplaceStatus(str, Enum):
    VERIFIED_LIVE_LISTINGS = "verified_live_listings"
    EVENT_STARTING_PRICES = "event_starting_prices"
    EVENT_DISCOVERY_ONLY = "event_discovery_only"
    CREDENTIALS_REQUIRED = "credentials_required"
    PARTNER_APPROVAL_REQUIRED = "partner_approval_required"
    PAID_ACCESS_REQUIRED = "paid_access_required"
    RATE_LIMITED = "rate_limited"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    UNSUPPORTED = "unsupported"
    DIRECT_LINK_ONLY = "direct_link_only"
    NO_MATCH = "no_match"


class FreshnessStatus(str, Enum):
    FRESH = "fresh"
    CACHED = "cached"
    STALE = "stale"
    FAILED_REFRESH = "failed_refresh"
    UNAVAILABLE = "unavailable"


class SearchProgressState(str, Enum):
    QUEUED = "queued"
    SEARCHING = "searching"
    COMPLETED = "completed"
    FAILED = "failed"


class MarketplaceCapabilities(ApiModel):
    event_discovery: bool = False
    event_level_pricing: bool = False
    live_ticket_listings: bool = False
    sample_top_deals: bool = False
    mandatory_fee_inclusion: bool = False
    detailed_fee_breakdown: bool = False
    ticket_quantity_verification: bool = False
    seat_adjacency_verification: bool = False
    section_information: bool = False
    row_information: bool = False
    direct_listing_urls: bool = False
    direct_event_urls: bool = False
    credential_required: bool = False


class MarketplaceEvent(ApiModel):
    marketplace: str
    external_event_id: str
    event_title: str
    event_date_utc: datetime | None = None
    venue_name: str | None = None
    city: str | None = None
    state: str | None = None
    event_url: str | None = None
    matching_confidence: float = Field(ge=0.0, le=1.0)
    match_reasons: list[str] = Field(default_factory=list)
    verified_at: datetime = Field(default_factory=utc_now)
    raw_ticket_count: int | None = None
    raw_listing_count: int | None = None
    raw_starting_price_cents: int | None = None
    raw_max_price_cents: int | None = None


class CanonicalEvent(ApiModel):
    id: str
    name: str
    short_name: str | None = None
    sport: str
    league: str
    league_slug: str
    gender: GenderCategory = GenderCategory.UNKNOWN
    home_team: str
    away_team: str
    home_team_abbr: str | None = None
    away_team_abbr: str | None = None
    home_team_id: str | None = None
    away_team_id: str | None = None
    start_time_utc: datetime
    local_timezone: str = "America/New_York"
    local_date_display: str | None = None
    local_time_display: str | None = None
    venue: str = "TBD"
    city: str | None = None
    state: str | None = None
    country: str = "US"
    neutral_site: bool = False
    postseason: bool = False
    status: EventStatus = EventStatus.SCHEDULED
    source: str = "espn"
    source_event_id: str | None = None
    marketplace_mappings: dict[str, MarketplaceEvent] = Field(default_factory=dict)


class TicketListing(ApiModel):
    id: str
    external_listing_id: str | None = None
    marketplace: str
    canonical_event_id: str
    section: str | None = None
    row: str | None = None
    seat_numbers: str | None = None
    available_quantity: int | None = None
    allowed_purchase_quantities: list[int] | None = None
    adjacency_status: AdjacencyStatus = AdjacencyStatus.UNKNOWN
    # Integer cents ONLY. None means unknown — NEVER coerce unknown fees to 0!
    base_price_cents: int | None = None
    mandatory_fees_cents: int | None = None
    taxes_cents: int | None = None
    all_in_price_cents: int | None = None
    total_price_cents: int | None = None
    currency: str = "USD"
    fee_inclusion_status: FeeInclusionStatus = FeeInclusionStatus.UNAVAILABLE
    price_verification_status: PriceVerificationStatus = PriceVerificationStatus.PRICE_UNAVAILABLE
    deal_score: float | None = None
    is_sample_deal: bool = False
    restrictions: list[str] = Field(default_factory=list)
    purchase_url: str | None = None
    is_exact_event_url: bool = False
    retrieved_at: datetime = Field(default_factory=utc_now)


class PriceSummary(ApiModel):
    """Event-level or starting price representation (distinct from individual listings)."""

    price_per_ticket_cents: int | None = None
    base_price_cents: int | None = None
    mandatory_fees_cents: int | None = None
    taxes_cents: int | None = None
    max_price_cents: int | None = None
    estimated_total_cents: int | None = None
    currency: str = "USD"
    fee_inclusion_status: FeeInclusionStatus = FeeInclusionStatus.UNAVAILABLE
    price_verification_status: PriceVerificationStatus = PriceVerificationStatus.PRICE_UNAVAILABLE
    fee_note: str | None = None
    ticket_count: int | None = None
    listing_count: int | None = None


class MarketplaceSearchResult(ApiModel):
    marketplace: str
    marketplace_name: str
    tier: int = 1
    canonical_event_id: str
    requested_quantity: int
    require_adjacent: bool = True
    progress_state: SearchProgressState = SearchProgressState.COMPLETED
    status: MarketplaceStatus
    status_message: str
    is_comparable: bool = False
    is_fallback_link_only: bool = False
    matched_event: MarketplaceEvent | None = None
    # Verified individual eligible listings (when supported)
    eligible_listings: list[TicketListing] = Field(default_factory=list)
    cheapest_eligible_listing: TicketListing | None = None
    # Event-level advertised starting price (NOT an individual seat listing!)
    advertised_starting_price: PriceSummary | None = None
    price_verification_status: PriceVerificationStatus = PriceVerificationStatus.PRICE_UNAVAILABLE
    availability_status: AvailabilityStatus = AvailabilityStatus.UNKNOWN
    price_difference_from_cheapest_cents: int | None = None
    purchase_url: str | None = None
    purchase_url_type: str = "search"  # "listing" | "event" | "search"
    freshness: FreshnessStatus = FreshnessStatus.FRESH
    retrieved_at: datetime = Field(default_factory=utc_now)
    provider_updated_at: str | None = None
    latency_ms: int | None = None
    error_message: str | None = None
    capabilities: MarketplaceCapabilities = Field(default_factory=MarketplaceCapabilities)
    warnings: list[str] = Field(default_factory=list)


class ComparisonResult(ApiModel):
    search_id: str
    canonical_event: CanonicalEvent
    requested_quantity: int
    require_adjacent: bool = True
    results: list[MarketplaceSearchResult] = Field(default_factory=list)
    cheapest_comparable_marketplace: str | None = None
    cheapest_comparable_marketplace_name: str | None = None
    cheapest_comparable_price_cents: int | None = None
    cheapest_comparable_total_cents: int | None = None
    cheapest_comparable_verification_status: PriceVerificationStatus | None = None
    cheapest_comparable_url: str | None = None
    cheapest_verified_listing: TicketListing | None = None
    lowest_advertised_marketplace: str | None = None
    lowest_advertised_marketplace_name: str | None = None
    lowest_advertised_price_cents: int | None = None
    lowest_advertised_fee_status: FeeInclusionStatus | None = None
    marketplaces_total: int = 0
    marketplaces_checked: int = 0
    marketplaces_successful: int = 0
    marketplaces_failed: int = 0
    comparable_count: int = 0
    non_comparable_price_count: int = 0
    complete: bool = False
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    duration_ms: int | None = None


class ProviderHealth(ApiModel):
    id: str
    name: str
    tier: int
    enabled: bool = True
    auth_type: str
    configured: bool = False
    required_env_vars: list[str] = Field(default_factory=list)
    default_status: MarketplaceStatus
    current_status: MarketplaceStatus
    capabilities: MarketplaceCapabilities
    fee_policy: str
    acquisition_method: str
    docs_url: str | None = None
    website_url: str
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    avg_latency_ms: float | None = None
    request_count: int = 0
    error_count: int = 0


class CompareRequest(ApiModel):
    event_id: str
    quantity: int = Field(default=1, ge=1, le=8)
    require_adjacent: bool = True


class SearchResponse(ApiModel):
    query: str
    parsed: dict[str, Any]
    events: list[CanonicalEvent]
    total: int
    cached: bool = False
    latency_ms: int = 0
