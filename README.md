# TicketCompare

**Google Flights for sporting event tickets.** Search any upcoming US sporting event in natural language, compare real ticket prices across major resale marketplaces concurrently, and jump straight to the cheapest verified option with transparent all-in fee normalization.

> Built as a local-first web application with **zero paid APIs** and **no mock data** in live mode.

## Quick Start (Single Command)

```bash
./start.sh
```

Then open **`http://127.0.0.1:8000`**.

- API docs (OpenAPI/Swagger): `http://127.0.0.1:8000/docs`
- Integration health matrix: `http://127.0.0.1:8000/status`

## What's Implemented

- **Natural-language event search** (no LLM API needed) across **11 US sports leagues**: NFL, NCAA Football, NBA, WNBA, NCAA Men's Basketball, NCAA Women's Basketball, NHL, MLB, MLS, NCAA Men's Soccer, and UFC.
  - Supports team names, aliases, nicknames, abbreviations, home/away qualifiers, date ranges (`"this weekend"`, `"in January"`, `"Jan 3"`), and cities (`"near Columbus"`).
- **Canonical event matching engine** guarding against:
  - Men's vs. women's crossover
  - Distinct campus confusion (`Purdue` vs `Purdue Fort Wayne`, `Ohio` vs `Ohio State`, `Michigan` vs `Michigan State`)
  - Parking passes, hospitality upgrades, season tickets, multi-game plans, and **non-admission club passes** (such as `Lexus Club Pass (No Admission)`)
  - Time zone / UTC midnight rollovers and wrong-venue flex duplicates
- **Fee-transparent price normalization** using integer cents (`None` = unknown, never coerced to `$0`).
  - Verified all-in starting prices are ranked separately from pre-fee or unverified-fee prices.
  - Shows exact base + mandatory fee delta on Vivid Seats when available.
- **Concurrent marketplace search & progressive SSE streaming** across all 11 target marketplaces.
- **Clean, responsive consumer UI** inspired by Google Flights with quantity selector (1–8), seats-together preference, filters, sorting, expandable Vivid Seats sample top deals, manual refresh, and recent searches stored locally.
- **SQLite WAL caching & persistence** for fast repeat queries, event mappings, and provider health tracking.

## Marketplace Coverage

| Marketplace | Status | Auth Required |
|---|---|---|
| **Vivid Seats** | **Live all-in starting price + base/fee breakdown + sample top deals** | None |
| **TickPick** | **Live all-in starting price (no buyer fees)** | None |
| **TicketSmarter** | **Live starting price (unverified fees — separate section)** | None |
| **Gametime** | **Verified direct event links via public sitemap (`/*listings` disallowed)** | None |
| **SeatGeek** | Ready — official Platform API v2 adapter | Free `SEATGEEK_CLIENT_ID` |
| **Ticketmaster** | Ready — official Discovery API v2 adapter (discovery only) | Free `TICKETMASTER_API_KEY` |
| **StubHub** | Ready — official OAuth 2.0 adapter skeleton | Partner approval |
| **Viagogo** | Ready — official OAuth 2.0 adapter skeleton | Partner approval |
| **AXS / TicketNetwork / TicketCity** | Direct link fallbacks | Enterprise / closed |

See [MARKETPLACE_RESEARCH.md](MARKETPLACE_RESEARCH.md) and [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md) for full details.

## Optional Configuration

Copy `.env.example` to `.env` to enable free developer keys for SeatGeek or Ticketmaster:

```bash
cp .env.example .env
# Edit .env with SEATGEEK_CLIENT_ID and/or TICKETMASTER_API_KEY
./start.sh
```

Missing credentials never prevent TicketCompare from starting.

## Testing

```bash
# Backend unit, integration & API tests
cd backend && .venv/bin/pytest -v

# Frontend unit tests & production build
cd frontend && npm test && npm run build
```

## Documentation

- [MARKETPLACE_RESEARCH.md](MARKETPLACE_RESEARCH.md) — API feasibility research, `robots.txt` posture, and PoC evidence
- [ARCHITECTURE.md](ARCHITECTURE.md) — System design, matching engine, normalization, concurrency, and security
- [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md) — Current marketplace capability matrix
- [REAL_WORLD_VALIDATION.md](REAL_WORLD_VALIDATION.md) — Live validation results across 6 sporting events and bugs caught
- [ROADMAP.md](ROADMAP.md) — Recommended next steps
- [AGENTS.md](AGENTS.md) — Conventions and commands for future coding agents

## Known Limitations

- Public SSR/JSON-LD sources expose **event-level starting prices** (plus up to 5 sample top deals on Vivid Seats), not full seat-level inventory or seller split rules. Always confirm exact quantity, adjacent seating, taxes, and delivery fees at checkout.
- StubHub, Viagogo, AXS, and TicketNetwork require commercial partner/affiliate approval for live API data.
- TicketCompare does not sell tickets, process payments, or automate purchases.
