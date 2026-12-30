# Marketplace Integration Status (`INTEGRATION_STATUS.md`)

**Last updated:** 2026-12-29

| Marketplace | Tier | Live Listings | Starting Prices | Event Discovery | Fee Verified | Qty / Split Verified | Auth Required | Current Status |
|---|---|---|---|---|---|---|---|---|
| **Vivid Seats** | 1 | Sample top deals (up to 5) | **Yes (Live)** | **Yes** | **Yes (base + fee delta; taxes extra)** | No (SSR only) | None | **Active — Live All-In** |
| **TickPick** | 1 | No | **Yes (Live)** | **Yes** | **Yes (no buyer fees; taxes extra)** | No | None | **Active — Live All-In** |
| **TicketSmarter** | 2 | No | Yes (Live, unverified fees) | **Yes** | **No (matches pre-fee base)** | No | None | **Active — Separate Non-Comparable Tier** |
| **Gametime** | 1 | No | No (`/*listings` disallowed) | **Yes (XML sitemap)** | N/A | No | None (partner for API) | **Active — Verified Event Link Only** |
| **SeatGeek** | 1 | No | Ready (API v2) | Ready | Conservative until live-verified | No | Free `SEATGEEK_CLIENT_ID` | **Adapter Ready — API Key Required** |
| **Ticketmaster** | 1 | No | Deprecated on public tier | Ready | N/A on public tier | No | Free `TICKETMASTER_API_KEY` | **Adapter Ready — API Key Required** |
| **StubHub** | 1 | No | Ready (OAuth) | Ready (OAuth) | Partner tier dependent | No | Partner OAuth (`STUBHUB_*`) | **Adapter Ready — Partner Approval Required** |
| **Viagogo** | 2 | No | Ready (OAuth) | Ready (OAuth) | Partner tier dependent | No | Partner OAuth (`VIAGOGO_*`) | **Adapter Ready — Partner Approval Required** |
| **AXS** | 2 | No | No | No | N/A | No | Enterprise API only | **Direct Search Link Fallback** |
| **TicketNetwork** | 2 | No | No | No | N/A | No | B2B Mercury / Awin feed | **Direct Search Link Fallback** |
| **TicketCity** | 2 | No | No | No | N/A | No | Legacy API closed | **Direct Site Link Fallback** |

## Activating Optional Official APIs

1. Copy `.env.example` to `.env`.
2. Add free keys obtained from:
   - **SeatGeek:** https://developer.seatgeek.com/ (`SEATGEEK_CLIENT_ID`, optional `SEATGEEK_CLIENT_SECRET`)
   - **Ticketmaster:** https://developer.ticketmaster.com/ (`TICKETMASTER_API_KEY`)
3. Restart `./start.sh`. Check `/status` in the UI or `GET /api/marketplaces/status`.
