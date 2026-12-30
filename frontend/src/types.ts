export interface MarketplaceCapabilities {
  eventDiscovery: boolean
  eventLevelPricing: boolean
  liveTicketListings: boolean
  sampleTopDeals: boolean
  mandatoryFeeInclusion: boolean
  detailedFeeBreakdown: boolean
  ticketQuantityVerification: boolean
  seatAdjacencyVerification: boolean
  sectionInformation: boolean
  rowInformation: boolean
  directListingUrls: boolean
  directEventUrls: boolean
  credentialRequired: boolean
}

export interface MarketplaceEvent {
  marketplace: string
  externalEventId: string
  eventTitle: string
  eventDateUtc: string | null
  venueName: string | null
  city: string | null
  state: string | null
  eventUrl: string | null
  matchingConfidence: number
  matchReasons: string[]
  verifiedAt: string
  rawTicketCount: number | null
  rawListingCount: number | null
  rawStartingPriceCents: number | null
  rawMaxPriceCents: number | null
}

export interface CanonicalEvent {
  id: string
  name: string
  shortName: string | null
  sport: string
  league: string
  leagueSlug: string
  gender: 'mens' | 'womens' | 'mixed' | 'unknown'
  homeTeam: string
  awayTeam: string
  homeTeamAbbr: string | null
  awayTeamAbbr: string | null
  startTimeUtc: string
  localTimezone: string
  localDateDisplay: string | null
  localTimeDisplay: string | null
  venue: string
  city: string | null
  state: string | null
  country: string
  neutralSite: boolean
  postseason: boolean
  status: string
  source: string
  marketplaceMappings: Record<string, MarketplaceEvent>
}

export type FeeInclusionStatus =
  | 'all_in_with_taxes'
  | 'all_in_taxes_unknown'
  | 'base_before_fees'
  | 'fee_status_unknown'
  | 'unavailable'

export type PriceVerificationStatus =
  | 'verified_final_price'
  | 'verified_all_in_taxes_unknown'
  | 'advertised_starting_all_in'
  | 'price_before_mandatory_fees'
  | 'estimated_or_unverified'
  | 'price_unavailable'

export type MarketplaceStatus =
  | 'verified_live_listings'
  | 'event_starting_prices'
  | 'event_discovery_only'
  | 'credentials_required'
  | 'partner_approval_required'
  | 'paid_access_required'
  | 'rate_limited'
  | 'temporarily_unavailable'
  | 'unsupported'
  | 'direct_link_only'
  | 'no_match'

export interface TicketListing {
  id: string
  externalListingId: string | null
  marketplace: string
  canonicalEventId: string
  section: string | null
  row: string | null
  seatNumbers: string | null
  availableQuantity: number | null
  allowedPurchaseQuantities: number[] | null
  adjacencyStatus: string
  basePriceCents: number | null
  mandatoryFeesCents: number | null
  taxesCents: number | null
  allInPriceCents: number | null
  totalPriceCents: number | null
  currency: string
  feeInclusionStatus: FeeInclusionStatus
  priceVerificationStatus: PriceVerificationStatus
  dealScore: number | null
  isSampleDeal: boolean
  restrictions: string[]
  purchaseUrl: string | null
  isExactEventUrl: boolean
  retrievedAt: string
}

export interface PriceSummary {
  pricePerTicketCents: number | null
  basePriceCents: number | null
  mandatoryFeesCents: number | null
  taxesCents: number | null
  maxPriceCents: number | null
  estimatedTotalCents: number | null
  currency: string
  feeInclusionStatus: FeeInclusionStatus
  priceVerificationStatus: PriceVerificationStatus
  feeNote: string | null
  ticketCount: number | null
  listingCount: number | null
}

export interface MarketplaceSearchResult {
  marketplace: string
  marketplaceName: string
  tier: number
  canonicalEventId: string
  requestedQuantity: number
  requireAdjacent: boolean
  progressState: 'queued' | 'searching' | 'completed' | 'failed'
  status: MarketplaceStatus
  statusMessage: string
  isComparable: boolean
  isFallbackLinkOnly: boolean
  matchedEvent: MarketplaceEvent | null
  eligibleListings: TicketListing[]
  cheapestEligibleListing: TicketListing | null
  advertisedStartingPrice: PriceSummary | null
  priceVerificationStatus: PriceVerificationStatus
  availabilityStatus: string
  priceDifferenceFromCheapestCents: number | null
  purchaseUrl: string | null
  purchaseUrlType: 'listing' | 'event' | 'search' | string
  freshness: 'fresh' | 'cached' | 'stale' | 'failed_refresh' | 'unavailable'
  retrievedAt: string
  providerUpdatedAt: string | null
  latencyMs: number | null
  errorMessage: string | null
  capabilities: MarketplaceCapabilities
  warnings: string[]
}

export interface ComparisonResult {
  searchId: string
  canonicalEvent: CanonicalEvent
  requestedQuantity: number
  requireAdjacent: boolean
  results: MarketplaceSearchResult[]
  cheapestComparableMarketplace: string | null
  cheapestComparableMarketplaceName: string | null
  cheapestComparablePriceCents: number | null
  cheapestComparableTotalCents: number | null
  cheapestComparableVerificationStatus: PriceVerificationStatus | null
  cheapestComparableUrl: string | null
  cheapestVerifiedListing: TicketListing | null
  lowestAdvertisedMarketplace: string | null
  lowestAdvertisedMarketplaceName: string | null
  lowestAdvertisedPriceCents: number | null
  lowestAdvertisedFeeStatus: FeeInclusionStatus | null
  marketplacesTotal: number
  marketplacesChecked: number
  marketplacesSuccessful: number
  marketplacesFailed: number
  comparableCount: number
  nonComparablePriceCount: number
  complete: boolean
  startedAt: string
  completedAt: string | null
  durationMs: number | null
}

export interface SearchResponse {
  query: string
  parsed: {
    raw: string
    teams: string[]
    leagues: string[]
    gender: string
    city: string | null
    homeOnly: boolean
    awayOnly: boolean
    nextGame: boolean
    dateStart: string | null
    dateEnd: string | null
    keywords: string[]
  }
  events: CanonicalEvent[]
  total: number
  cached: boolean
  latencyMs: number
}

export interface ProviderHealth {
  id: string
  name: string
  tier: number
  enabled: boolean
  authType: string
  configured: boolean
  requiredEnvVars: string[]
  defaultStatus: MarketplaceStatus
  currentStatus: MarketplaceStatus
  capabilities: MarketplaceCapabilities
  feePolicy: string
  acquisitionMethod: string
  docsUrl: string | null
  websiteUrl: string
  lastSuccessAt: string | null
  lastErrorAt: string | null
  lastError: string | null
  avgLatencyMs: number | null
  requestCount: number
  errorCount: number
}

export interface RecentSearch {
  query: string
  quantity: number
  timestamp: number
}
