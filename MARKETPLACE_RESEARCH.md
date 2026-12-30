# Marketplace Data Acquisition Research (`MARKETPLACE_RESEARCH.md`)

**Research date:** 2026-12-29  
**Environment:** macOS 27.3 (arm64), Python 3.13.5, Node v26.14.0, uv 0.13.12  
**User-Agent used for all PoCs:** `TicketCompare-Research/0.1 (sports ticket feasibility check)`  
**Compliance posture:** Strictly respected `robots.txt`, HTTP status codes, authentication requirements, and anti-bot boundaries. No CAPTCHAs, WAFs, credentials, or disallowed endpoints were bypassed.

## Executive Summary

Three Tier 1 / Tier 2 marketplaces expose legitimate, `robots.txt`-compliant, zero-credential public structured data with real upcoming sporting event prices today:

1. **Vivid Seats** — Best live data available without credentials. Accessible via both ESPN's public unauthenticated event feed (`competitions[0].tickets`) and Vivid Seats' own SSR event page (`__NEXT_DATA__` + Schema.org `SportsEvent` JSON-LD). Explicitly separates **`minPrice`** (pre-fee base price) from **`minAipPrice`** (all-in price including mandatory fees), reports `listingCount`, `ticketCount`, `showAip`, `priceUpdatedAt`, and sample `topDeals` (section, row, price, score).
2. **TickPick** — Accessible via `/search?q=...` (returns exact men's/women's performer slugs) and performer pages (`/ncaa-basketball/...`, `/nba/...`, `/nhl/...`, `/nfl/...`), each embedding up to 21 Schema.org `SportsEvent` JSON-LD blocks with exact `lowPrice`, `highPrice`, `startDate`, `location`, and direct purchase URL. TickPick explicitly guarantees zero buyer-side service fees ("all-in"). Individual event pages returned HTTP 403 and are not accessed.
3. **TicketSmarter** — Explicitly invites sitemap crawling in `robots.txt` and exposes `/search?q=...` (HTTP 200) with up to 25 Schema.org `SportsEvent` JSON-LD blocks including `AggregateOffer` (`lowPrice`, `highPrice`, `url`). **Critical finding:** Empirically, TicketSmarter's JSON-LD `lowPrice` sits ~14–17% above Vivid Seats' pre-fee base and below both Vivid Seats' and TickPick's all-in prices, and its page includes a rule note referencing unresolved location-dependent all-in pricing. Fee inclusion is therefore **unverified** and classified separately so it is never blindly ranked above confirmed all-in prices.

One additional Tier 1 marketplace provides verified event discovery without pricing:

4. **Gametime** — `robots.txt` explicitly disallows `/*listings` (strictly honored). Public sitemap `https://gametime.co/sitemap/sport-events.xml` (29,972 sports events) and individual event pages return HTTP 200 with Schema.org `SportsEvent` JSON-LD metadata (teams, venue, address, geo, startDate, URL) but **no `offers` / price block**.

All other target marketplaces require free developer keys (**SeatGeek**, **Ticketmaster**), partner/affiliate approval (**StubHub**, **Viagogo**, **TicketNetwork**, **AXS**), or have closed API onboarding (**TicketCity**). TicketCompare implements complete, real API adapters for **SeatGeek**, **Ticketmaster**, **StubHub**, and **Viagogo** that activate automatically when credentials are supplied in `.env`, and provides honest fallback statuses and links when unconfigured.

## Regulatory Context: FTC Rule on Unfair or Deceptive Fees

The FTC "Junk Fees Rule" (16 C.F.R. Part 464) took effect **May 12, 2025**, requiring live-event ticket sellers and resellers in the US to display the total price including all mandatory service/facility/processing fees upfront (government taxes, optional shipping, and optional add-ons excluded). Despite this mandate, structured data feeds (JSON-LD `lowPrice`) do not universally guarantee whether a field reflects pre-fee base or all-in price — which our Vivid Seats vs. TicketSmarter PoC directly demonstrated. TicketCompare therefore never assumes unknown fees are zero.

---

## Proof-of-Concept Evidence Table

| Event | Vivid Seats `minPrice` (pre-fee) | Vivid Seats `minAipPrice` (all-in) | TickPick JSON-LD `lowPrice` (all-in) | TicketSmarter JSON-LD `lowPrice` (unverified fee) |
|---|---|---|---|---|
| **USC Trojans at Purdue Boilermakers MBB** (Dec 30, 2026) | `$43.88` | **`$62.00`** (578 tix / 239 listings) | **`$61.00`** | `$51.30` |
| **Indianapolis Colts at Cleveland Browns NFL** (Jan 3, 2027) | `$25.35` | **`$36.00`** (7,572 tix / 1,742 listings) | **`$33.00`** | `$28.83` |
| **LA Lakers vs. Houston Rockets NBA** (Dec 29, 2026) | — (via ESPN on upcoming dates) | — | **`$197.00`** (20 games parsed) | — |
| **Columbus Blue Jackets vs. Washington Capitals NHL** (Dec 31, 2026) | — | — | **`$50.00`** (20 games parsed) | — |

---

## Detailed Marketplace Matrix

### Tier 1: Essential Marketplaces

#### 1. Ticketmaster
- **Official Docs:** https://developer.ticketmaster.com/products-and-docs/apis/discovery-api/v2/
- **Acquisition Methods:** Official Discovery API v2 (`apikey` query param); Partner/Commerce/Inventory APIs for live inventory & resale (`TMR`).
- **Authentication:** Free self-service API key (`TICKETMASTER_API_KEY`) for Discovery API (5,000 calls/day, 5 req/sec). Partner/Commerce APIs require commercial approval.
- **PoC Result:** `GET https://app.ticketmaster.com/discovery/v2/events.json?size=1` returned `HTTP 401` without `apikey`. `robots.txt` HTTP 200.
- **Pricing & Inventory Capabilities:** Public Discovery API **removed/deprecated `priceRanges`** for most events due to dynamic pricing volatility. Event discovery, venue metadata, and direct purchase URLs work reliably with a free key; live pricing/inventory requires Partner/Commerce API approval.
- **Fee Transparency:** N/A on public Discovery API. Partner APIs return fee breakdowns.
- **Integration Strategy:** Complete Discovery API v2 adapter implemented; activates when `TICKETMASTER_API_KEY` is set. Reports `credentials_required` (and honest search link fallback) when unset.
- **Blockers:** Free key required for event discovery; commercial partner approval required for live pricing/inventory.

#### 2. SeatGeek
- **Official Docs:** https://platform.seatgeek.com/ | Developer Portal: https://developer.seatgeek.com/ (or https://seatgeek.com/account/develop)
- **Acquisition Methods:** Official Platform REST API v2 (`https://api.seatgeek.com/2/events?client_id=...`).
- **Authentication:** Free self-service `client_id` (`SEATGEEK_CLIENT_ID`). Optional `client_secret` (`SEATGEEK_CLIENT_SECRET`).
- **PoC Result:** `GET https://api.seatgeek.com/2/events?per_page=1` returned `HTTP 403 {"code":40307,"message":"Client is required - visit https://seatgeek.com/account/develop"}`. `robots.txt` returned HTTP 403.
- **Pricing & Inventory Capabilities:** With a free `client_id`, returns event discovery + `stats.lowest_price`, `stats.highest_price`, `stats.average_price`, `stats.median_price`, `stats.listing_count`, `stats.ticket_count`, and direct event `url`. Does **not** return individual seat-level listings or quantity-specific split eligibility on the public v2 endpoint.
- **Fee Transparency:** Under FTC 16 C.F.R. Part 464, SeatGeek displays all-in prices on its web/app; API `stats.lowest_price` fee inclusion should be verified once a `client_id` is configured (treated conservatively until verified).
- **Integration Strategy:** Complete Platform API v2 adapter implemented; activates immediately when `SEATGEEK_CLIENT_ID` is set.
- **Blockers:** Free `SEATGEEK_CLIENT_ID` required.

#### 3. TickPick
- **Official Docs / Affiliate:** https://www.tickpick.com/affiliates/ (Impact.com / Moonrover); broker-only OpenAPI docs exist for authorized sellers.
- **Acquisition Methods:** Public performer pages (`/ncaa-basketball/...`, `/nba/...`, `/nhl/...`, `/nfl/...`, `/mlb/...`, `/mls/...`, etc.) discovered via `/search?q=...`. Both return HTTP 200 and are permitted by `robots.txt` (which disallows `/Etickets/`, `/ajax/`, `/bid-*`, `/blog-promo/`, `/Widget.aspx`).
- **Authentication:** None required for public performer page JSON-LD. Partner API requires commercial approval.
- **PoC Result:**
  - `GET /search?q=purdue+basketball` → `HTTP 200` (1.35MB), cleanly separating `/ncaa-basketball/purdue-boilermakers-basketball-tickets/` from womens.
  - `GET /ncaa-basketball/purdue-boilermakers-basketball-tickets/` → `HTTP 200`, 21 `SportsEvent` JSON-LD blocks. Purdue vs USC Dec 30: `lowPrice: 61`, `highPrice: 814`, direct URL verified.
  - Lakers (20 events, `$197` lowest), Blue Jackets (20 events, `$50` lowest), Colts (2 events, Browns vs Colts `$33` lowest).
  - Individual event page returned `HTTP 403` — not accessed or bypassed.
- **Pricing & Inventory Capabilities:** Event-level advertised starting price (`lowPrice`), high price (`highPrice`), availability (`InStock`), event date/time, venue, direct purchase URL. **No** individual seat listings, quantity split rules, or adjacency via public JSON-LD.
- **Fee Transparency:** **All-in (mandatory fees included; taxes unknown).** TickPick explicitly states on-page: *"TickPick has no hidden fees at checkout... authentic tickets with absolutely no fees. Ever."*
- **Integration Strategy:** Live adapter using `/search?q=...` (cached) to resolve performer URL + JSON-LD `SportsEvent` extraction. Never hits `/ajax/` or individual 403 event pages.
- **Blockers:** No public consumer REST API for individual seat listings / quantity filtering.

#### 4. StubHub
- **Official Docs:** https://developer.stubhub.com/ | Affiliate: Partnerize
- **Acquisition Methods:** Official OAuth 2.0 Catalog/Events API for approved partners/affiliates. Seller APIs exist for inventory management.
- **Authentication:** OAuth 2.0 Client Credentials (`STUBHUB_CLIENT_ID`, `STUBHUB_CLIENT_SECRET`); requires partner/affiliate approval.
- **PoC Result:** `GET https://www.stubhub.com/purdue-boilermakers-basketball-tickets/performer/20911` returned `HTTP 403 Forbidden`. `robots.txt` HTTP 200.
- **Pricing & Inventory Capabilities:** Partner API provides catalog discovery, minimum prices, and (at higher approval tiers) listing inventory. Public access is blocked.
- **Fee Transparency:** All-in on consumer site under FTC rule; API depends on endpoint/tier.
- **Integration Strategy:** Complete OAuth 2.0 adapter skeleton implemented; activates when `STUBHUB_CLIENT_ID` and `STUBHUB_CLIENT_SECRET` are provided. Honest `partner_approval_required` status + direct search link fallback when unconfigured.
- **Blockers:** Partner/affiliate approval + OAuth credentials required; public pages return HTTP 403.

#### 5. Gametime
- **Official Docs / Affiliate:** Affiliate programs via Takeads, Sovrn Commerce, FlexOffers. No public consumer developer API (B2B POS API only).
- **Acquisition Methods:** Public XML sitemap `https://gametime.co/sitemap/sport-events.xml` (29,972 sports events) + individual public event pages. **`robots.txt` explicitly disallows `/*listings`**, which we strictly respect.
- **Authentication:** None for sitemap/event metadata; B2B partner approval for inventory API.
- **PoC Result:**
  - `GET /sitemap/index.xml` → `HTTP 200`.
  - `GET /sitemap/sport-events.xml` → `HTTP 200`, 29,972 URLs.
  - Sample WBB and NBA Lakers event pages → `HTTP 200`, 6 JSON-LD blocks containing `SportsEvent` name, venue, address, geo, startDate, URL — **NO `offers` / price data**.
  - Note: Purdue men's basketball was not present in `sport-events.xml` at time of check (women's games were).
- **Pricing & Inventory Capabilities:** **Event discovery and direct event links only** (no pricing without authorized partner access).
- **Fee Transparency:** N/A without pricing access.
- **Integration Strategy:** Live discovery-only adapter indexing/matching `sport-events.xml` (cached long-lived in SQLite) to return verified direct event URLs when matched, falling back to search link otherwise. Never touches `/*listings`.
- **Blockers:** No public pricing feed; `/*listings` disallowed by `robots.txt`.

#### 6. Vivid Seats
- **Official Docs / Affiliate:** Affiliate program via Impact.com, FlexOffers, Skimlinks. B2B seller APIs only; no open public consumer REST API.
- **Acquisition Methods:**
  1. **ESPN public unauthenticated sports API** (`site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard` and `/teams/{id}/schedule`) embeds official Vivid Seats ticket feeds (`competitions[0].tickets`: production ID, `startingPrice`, `maxPrice`, `numberAvailable`, `totalPostings`, direct URL). Note: we strip ESPN's `wsUser=717` affiliate query parameter — verified clean canonical URL returns `HTTP 200`.
  2. **Vivid Seats SSR event page** (`robots.txt` allows event pages, `HTTP 200`, embeds Schema.org `SportsEvent` JSON-LD + `__NEXT_DATA__` with `initialProductionDetailsData.data` and `initialTopDealListingsData.data.topDeals`).
- **Authentication:** None required for ESPN public feed or Vivid Seats public SSR event pages.
- **PoC Result:**
  - `USC Trojans at Purdue MBB` (production `7026424`): `minPrice: 43.88` (pre-fee base), **`minAipPrice: 62`** (all-in, matches ESPN `startingPrice: 62.0` and JSON-LD `lowPrice: 62`), `showAip: true`, `listingCount: 239`, `ticketCount: 578`, `priceUpdatedAt: 2026-12-30T02:07:32.450Z`, plus 5 `topDeals` listings with `section`, `row`, `price`, `score` (`lowestPrice: '63.00'`).
  - `Indianapolis Colts at Cleveland Browns` (production `6489430`): `minPrice: 25.35`, **`minAipPrice: 36`**, `showAip: true`, `ticketCount: 7572`, `listingCount: 1742`.
- **Pricing & Inventory Capabilities:** Verified **all-in** starting price + **base** price breakdown (exact mandatory fee delta!), total `listingCount`, total `ticketCount`, max price, price freshness timestamp, and up to 5 sample `topDeals` (section, row, all-in price, deal score). Does **not** expose full seat-level quantity/split eligibility rules via SSR `topDeals`.
- **Fee Transparency:** **Best-in-class.** Explicit `minPrice` (pre-fee) and `minAipPrice` (all-in including mandatory fees; taxes excluded/unknown).
- **Integration Strategy:** Primary live pricing adapter! Uses ESPN `tickets` feed to match Vivid Seats production ID (strictly validating venue/date/teams to reject duplicate/wrong entries like the NFL flex/reverse entry observed for Steelers/Titans!), then enriches live via Vivid Seats SSR `__NEXT_DATA__` for exact base vs. all-in breakdown, `priceUpdatedAt`, and sample `topDeals`.
- **Blockers:** Full seat-by-seat quantity/split inventory requires commercial/broker API access. Note that ESPN API is unofficial and schema could change; adapter handles errors gracefully.

---

### Tier 2: Additional Major Marketplaces

#### 7. AXS
- **Docs:** https://solutions.axs.com/ (AXS Anywhere enterprise distribution).
- **PoC Result:** `GET https://www.axs.com/sports` → `HTTP 403 Forbidden`. `robots.txt` HTTP 200 (lists sitemap index).
- **Status:** `partner_approval_required`. Enterprise B2B API only; direct search link fallback provided.

#### 8. TicketNetwork
- **Docs:** https://www.ticketnetwork.com/ (Mercury Retail API); affiliate via Awin / Sovrn.
- **PoC Result:** `GET https://www.ticketnetwork.com/robots.txt` → `HTTP 429 Too Many Requests`.
- **Status:** `partner_approval_required`. Requires B2B/affiliate agreement; direct search link fallback provided.

#### 9. TicketCity
- **Docs:** Legacy Affiliate API v1 closed to new signups. Affiliate links via FlexOffers.
- **PoC Result:** Homepage `HTTP 200` (no event JSON-LD); `/search/`, `/sitemap.xml`, `/nfl-tickets.html`, `/college-basketball-tickets/...` returned `HTTP 404`.
- **Status:** `unsupported` / `direct_link_only`.

#### 10. TicketSmarter
- **Docs / Affiliate:** CJ Affiliate (CSV data feeds), FlexOffers.
- **PoC Result:** `robots.txt` explicitly invites XML sitemap discovery (`sitemap-event-1..4.xml.gz`, 50,000 events each). `GET /search?q=purdue+basketball` → `HTTP 200`, 25 `SportsEvent` JSON-LD blocks (`USC at Purdue MBB`: `lowPrice: 51.30`, `Colts at Browns`: `lowPrice: 28.83`).
- **Fee Transparency:** **UNVERIFIED.** Empirically between Vivid Seats pre-fee base (`$43.88` / `$25.35`) and all-in (`$62` / `$36`), and page scripts contain location-dependent all-in fallback text. Therefore classified as `price_before_mandatory_fees` / `unverified_fee_status` and displayed in a **separate non-comparable tier**.
- **Integration Strategy:** Live adapter via `/search?q=...` JSON-LD parsing, strictly excluding parking passes and matching canonical event attributes.

#### 11. Viagogo
- **Docs:** https://developer.viagogo.net/ (well-documented OAuth 2.0 Catalog/Inventory/Orders API).
- **PoC Result:** `GET https://www.viagogo.com/` → `HTTP 403 Forbidden`. `robots.txt` HTTP 200.
- **Status:** `partner_approval_required`. Complete OAuth 2.0 adapter skeleton implemented; activates with `VIAGOGO_CLIENT_ID` and `VIAGOGO_CLIENT_SECRET`.

---

### Tier 3: Additional Opportunities Evaluated

- **ESPN Public Sports API** (`site.api.espn.com`): Used as our **canonical event discovery backbone** across 11 leagues (NFL, NCAA FB, NBA, WNBA, NCAA MBB, NCAA WBB, NHL, MLB, MLS, NCAA Men's Soccer, UFC). Unauthenticated, fast, reliable, provides normalized teams, abbreviations, venues, city/state, UTC times, statuses, and Vivid Seats ticket references.
- **Ticket Evolution** (B2B wholesale exchange): Authorized broker/affiliate API aggregating 1,000+ resellers; requires business approval.
- **Tickets.dev** (paid third-party aggregator): Starter ~$50/mo (1,000 captures), Developer ~$300/mo. Paid access — **not purchased** per instructions.
- **TicketsData.com** (paid analytics/API): Starts at $499/mo, no free tier. **Not purchased**.

---

## Architecture Decision

- **Backend:** Python 3.13 + FastAPI + Pydantic v2 + `httpx` (async) + SQLite (TTL cache & event mapping persistence) + `zoneinfo`, managed with `uv`.
- **Frontend:** React + TypeScript + Vite + Tailwind CSS v4 + Lucide icons. Built static bundle served directly by FastAPI on `http://127.0.0.1:8000` so a single startup command runs the entire product.
- **Progressive Delivery:** Server-Sent Events (`GET /api/compare/{search_id}/stream`) streaming real per-marketplace state updates as concurrent async adapters finish.
- **Testing:** `pytest` (unit + integration + API), `vitest` (frontend unit), and Playwright (E2E + desktop/mobile screenshot visual review).
