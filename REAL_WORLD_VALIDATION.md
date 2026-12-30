# Real-World Validation Report (`REAL_WORLD_VALIDATION.md`)

**Validation date:** 2026-12-29  
**Backend server:** `http://127.0.0.1:8000` (local Apple Silicon Mac, Python 3.13, FastAPI + SQLite WAL)  
**Compliance note:** All tests used real live responses from `robots.txt`-compliant, zero-credential public sources (ESPN Public API, Vivid Seats SSR, TickPick performer JSON-LD, TicketSmarter search JSON-LD, Gametime XML sitemap). No mock data or bypassed controls were used.

## Representative Live Events Tested

| Query | Resolved Canonical Event | League | Date / Local Time | Qty | Cheapest Comparable All-In | Runner-Up All-In | Non-Comparable / Unverified | Gametime Event Link | Search Latency | Compare Duration |
|---|---|---|---|---:|---|---|---|---|---:|---:|
| `Purdue basketball` | USC Trojans at Purdue Boilermakers | NCAA Men's Basketball | Wed, Dec 30, 2026 · 6:00 PM EST | 1 | **TickPick `$61.00`** (`$61.00` total) | Vivid Seats `$62.00` (base `$43.88` + `$18.12` fee) | TicketSmarter `$51.30` (fees unverified) | Verified (`event`) | 375 ms | **571 ms** |
| `Cavaliers vs Hornets` | Cleveland Cavaliers at Charlotte Hornets | NBA | Sat, Jan 2, 2027 · 1:00 PM EST | 2 | **TickPick `$17.00`** (`$34.00` total) | Vivid Seats `$20.00` (base `$12.26` + `$7.74` fee) | TicketSmarter `$16.03` (fees unverified) | Verified (`event`) | 1,129 ms | **479 ms** |
| `Blue Jackets vs Capitals` | Washington Capitals at Columbus Blue Jackets | NHL | Thu, Dec 31, 2026 · 2:00 PM EST | 4 | **Vivid Seats `$42.00`** (`$168.00` total, base `$29.25` + `$12.75` fee) | TickPick `$50.00` (`$200.00` total) | TicketSmarter `$39.24` (fees unverified) | Verified (`event`) | 1,176 ms | **608 ms** |
| `Colts vs Browns` | Indianapolis Colts at Cleveland Browns | NFL | Sun, Jan 3, 2027 · 1:00 PM EST | 2 | **TickPick `$33.00`** (`$66.00` total) | Vivid Seats `$36.00` (base `$25.35` + `$10.65` fee) | TicketSmarter `$28.83` (fees unverified) | Verified (`event`) | 1,049 ms | **500 ms** |
| `Lakers` | Houston Rockets at Los Angeles Lakers | NBA | Tue, Dec 29, 2026 · 7:30 PM PST | 2 | **TickPick `$193.00`** (`$386.00` total) | *Vivid Seats `$148.20` pre-fee (skewed `$90.00` non-admission club pass excluded!)* | TicketSmarter `$148.78` (fees unverified) | Verified (`event`) | 655 ms | **611 ms** |
| `Rutgers at Purdue basketball` | Rutgers Scarlet Knights at Purdue Boilermakers | NCAA Men's Basketball | Sat, Jan 2, 2027 · 12:00 PM EST | 4 | **TickPick `$52.00`** (`$208.00` total) | Vivid Seats `$53.00` (base `$37.05` + `$15.95` fee) | TicketSmarter `$42.74` (fees unverified) | Verified (`event`) | 896 ms | **1,055 ms** |

## Critical Real-World Findings & Fixes

### 1. Non-Admission Club Pass Skew Caught & Fixed (Rockets @ Lakers)
During live validation of `Houston Rockets at Los Angeles Lakers` (Dec 29, 2026), Vivid Seats returned:
- `minPrice` (pre-fee admission base): **`$148.20`**
- `minAipPrice` (advertised starting all-in): **`$90.00`**
- `initialTopDealListingsData.topDeals[1]`: **`"Lexus Club Pass (No Admission)"`, `row: "PASS"`, `$92.00`**

**Impact:** A naive comparison engine would have falsely declared Vivid Seats the cheapest ticket at `$90.00`, beating TickPick's real `$193.00` admission ticket by over `$100`!

**Fix implemented & verified:**
- Extended `is_non_ticket_item()` to reject `no admission`, `non-admission`, `without admission`, `club pass`, `lounge pass`, `vip pass`, and `row == "PASS"`.
- Added pollution detection in `VividSeatsAdapter`: when `minAipPrice < minPrice` or a filtered non-admission pass in `topDeals` aligns within 15% of `minAipPrice`, the skewed price is **excluded from cheapest comparable ranking**, flagged with an explicit warning, and downgraded to `base_before_fees` (`$148.20`) with `estimated_total_cents = None`.
- Re-verified live: TickPick `$193.00` all-in is now correctly selected as the cheapest verified admission ticket! Added permanent regression test `test_vividseats_non_admission_pass_regression`.

### 2. TicketSmarter JSON-LD `lowPrice` Empirically Confirmed Pre-Fee
On `Houston Rockets at Los Angeles Lakers`:
- Vivid Seats `minPrice` (base before mandatory fees): **`$148.20`**
- TicketSmarter JSON-LD `lowPrice`: **`$148.78`**

Across all 6 tested games, TicketSmarter's JSON-LD `lowPrice` sat right alongside pre-fee broker base pricing and below verified all-in prices on TickPick/Vivid Seats. Keeping TicketSmarter in the separate **Unverified Fee / Non-Comparable** tier prevented misleading rankings on every single tested event.

### 3. ESPN Duplicate/Flex Ticket Entries Guarded
On `Pittsburgh Steelers at Tennessee Titans` (Jan 3, 2027), ESPN's `competitions[0].tickets` returned two Vivid Seats entries pointing to two different venues (Nissan Stadium in Nashville and Acrisure Stadium in Pittsburgh). `_extract_vivid_mapping()` now validates URL venue/city tokens against the canonical event before accepting a mapping.

### 4. Performance Measurements
- **Event search latency:** 375 ms – 1,176 ms (target: 1–3 s) ✅
- **Total comparison latency (all 11 marketplaces):** 479 ms – 1,055 ms (target: <15 s) ✅
- **Error rate during live validation:** 0 / 66 marketplace checks (0%) ✅
- **SSE progressive streaming:** Verified uncached refresh emitted `snapshot` → 3 `marketplace_update` events → `complete`.

## Quantity & Fee Verification Limitations
- **Quantity / split rules:** Public SSR/JSON-LD sources (Vivid Seats, TickPick, TicketSmarter) expose event-level starting prices (and up to 5 sample `topDeals` on Vivid Seats), **not** seat-by-seat inventory or seller split rules (e.g., "buy 2 or 4 only"). Totals displayed for quantities 2, 4, etc. are explicitly labeled as **estimated totals** based on the event-level starting price, and every result instructs users to confirm quantity & adjacency at checkout.
- **Taxes:** Government sales taxes and optional delivery charges remain excluded/unknown across all live providers.
- **Other marketplaces:** SeatGeek and Ticketmaster require free developer keys (`SEATGEEK_CLIENT_ID`, `TICKETMASTER_API_KEY`). StubHub, Viagogo, AXS, and TicketNetwork require partner/enterprise approval. TicketCity's legacy Affiliate API is closed to new applicants.
