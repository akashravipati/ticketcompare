# TicketCompare Architecture (`ARCHITECTURE.md`)

## Overview

TicketCompare is a local-first, single-repository web application inspired by Google Flights for sporting event tickets. It separates canonical event discovery, concurrent marketplace data acquisition, strict event matching, integer-cents price normalization, and transparent comparison UI.

```mermaid
flowchart LR
    UI["React + Vite + Tailwind UI"] -->|"REST + SSE"| API["FastAPI Backend"]
    API --> ESPN["ESPN Public Sports API\n(Canonical Event Discovery)"]
    API --> DB["SQLite WAL\n(TTL Cache, Mappings, Health)"]
    API --> MGR["Concurrent MarketplaceManager"]
    MGR --> VS["Vivid Seats Adapter\n(Live All-In + Base + Top Deals)"]
    MGR --> TP["TickPick Adapter\n(Live All-In JSON-LD)"]
    MGR --> TS["TicketSmarter Adapter\n(Live Unverified-Fee JSON-LD)"]
    MGR --> GT["Gametime Adapter\n(Sitemap Discovery Only)"]
    MGR --> SG["SeatGeek API v2 Adapter\n(Free SEATGEEK_CLIENT_ID)"]
    MGR --> TM["Ticketmaster Discovery v2\n(Free TICKETMASTER_API_KEY)"]
    MGR --> SH["StubHub / Viagogo OAuth\n(Partner Approval)"]
    MGR --> FB["AXS / TicketNetwork / TicketCity\n(Direct Link Fallbacks)"]
```

## Technology Choices

- **Backend: Python 3.13 + FastAPI + Pydantic v2 + `httpx` + SQLite + `rapidfuzz` + `zoneinfo`** (managed via `uv`). Chosen for clean async concurrency, strict schema validation, native timezone handling, fast local setup on Apple Silicon, and zero distributed infrastructure.
- **Frontend: React 19 + TypeScript + Vite 6 + Tailwind CSS v4 + Lucide Icons**. Built directly into `frontend/dist` and served by FastAPI so `./start.sh` launches the entire product at `http://127.0.0.1:8000`.
- **Progressive Delivery: Server-Sent Events (SSE)** via `GET /api/compare/{searchId}/stream`. Streams real per-marketplace state updates (`snapshot`, `marketplace_status`, `marketplace_update`, `complete`) as concurrent async requests finish.

## Core Modules

### 1. Canonical Event Discovery (`backend/app/espn_client.py`)
Queries ESPN's public unauthenticated API across 11 US sports leagues (NFL, NCAA Football, NBA, WNBA, NCAA Men's Basketball, NCAA Women's Basketball, NHL, MLB, MLS, NCAA Men's Soccer, UFC). Caches league team directories (24h) and schedules/scoreboards (10m).

### 2. Deterministic Query Parser & Matching Engine (`backend/app/normalizer.py`)
- Zero LLM API dependency. Parses team names, aliases, nicknames, abbreviations, gender qualifiers, leagues, cities (`in`/`near`), home/away flags, and date expressions (`today`, `tomorrow`, `this weekend`, `January`, `Jan 3`).
- Guards against distinct campus confusion (`Purdue` vs `Purdue Fort Wayne`, `Ohio` vs `Ohio State`, `Michigan` vs `Michigan State`), men's vs women's crossover, parking/hospitality/non-admission passes (`Lexus Club Pass (No Admission)`, `row="PASS"`, season tickets, mini-plans), venue mismatches (NFL flex duplicates), and UTC midnight rollovers.
- Rejects candidates below confidence threshold `0.72`.

### 3. Integer-Cents Price Normalization & Ranking
- All money stored as **integer cents** (`None` means unknown — never coerced to zero).
- Six explicit verification categories (`verified_final_price`, `verified_all_in_taxes_unknown`, `advertised_starting_all_in`, `price_before_mandatory_fees`, `estimated_or_unverified`, `price_unavailable`).
- Comparable all-in prices are ranked separately from pre-fee or fee-unverified prices.
- Vivid Seats SSR non-admission pass pollution detection automatically excludes skewed `minAipPrice` values when `minAipPrice < minPrice` or when a filtered non-admission item in `topDeals` aligns with `minAipPrice`.

### 4. Concurrent Orchestration (`backend/app/marketplaces/manager.py`)
- Runs all 11 adapters concurrently with bounded concurrency (`asyncio.Semaphore`), per-provider rate limiting, timeouts, limited retries with exponential backoff, and partial failure isolation.
- Deduplicates identical in-flight/recent requests within 45 seconds unless manual refresh is triggered.

### 5. Local Storage & Caching (`backend/app/db.py`)
SQLite in WAL mode (`data/ticketcompare.db`) with parameterized queries:
- `cache`: TTL-backed JSON cache (teams 24h, sitemaps 12h, event searches 10m, prices 90s).
- `canonical_events`: persisted canonical event snapshots.
- `event_mappings`: verified marketplace event IDs & URLs with confidence scores (24h).
- `provider_health`: latency, request count, error count, last success/error timestamps.

### 6. Security Controls (`backend/app/security.py`)
- HTTPS-only allowlisted marketplace URL validation (blocks `javascript:`, `http:`, open redirects, userinfo tricks, and IP literals).
- Strips third-party affiliate parameters (`wsUser=717`) from ESPN-sourced Vivid Seats links.
- Secret redaction on error/log messages; credentials stay exclusively server-side in `.env`.
- Security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`).
