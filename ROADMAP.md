# TicketCompare Roadmap (`ROADMAP.md`)

## High-Impact Next Steps
1. **Enable SeatGeek & Ticketmaster free API keys:** Configure `SEATGEEK_CLIENT_ID` and `TICKETMASTER_API_KEY` in `.env`, then verify live SeatGeek `stats.lowest_price` fee inclusion under FTC 16 C.F.R. Part 464.
2. **Partner/affiliate onboarding:** Apply for StubHub (Partnerize), Viagogo (`developer.viagogo.net`), and TicketNetwork (Awin) API/feed access to unlock Tier 1 seat-level inventory and quantity/split verification.
3. **True seat-level quantity & adjacency verification:** Once authorized inventory feeds are available, promote listings from `event_starting_prices` to `verified_live_listings` with exact allowed purchase quantities and seat adjacency badges.
4. **Expanded search & autocomplete:** Add instant team/event typeahead backed by cached ESPN team directories and venue coordinates for distance-based `"near <city>"` queries.
5. **Concerts & live entertainment:** Extend `CanonicalEvent` and query parsing beyond sports once authorized primary/secondary entertainment feeds are configured.
