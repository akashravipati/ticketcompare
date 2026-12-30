# Agent Instructions (`AGENTS.md`)

## Project Conventions
- **Single-repo layout:** `backend/` (Python 3.13, FastAPI, Pydantic v2, SQLite, `uv`) and `frontend/` (React 19, TypeScript, Vite 6, Tailwind CSS v4).
- **Money arithmetic:** Always use integer cents (`*_cents`). Never coerce unknown fees (`None`) to `0`.
- **Comparability rule:** Only mark `is_comparable = True` when mandatory fee inclusion is verified and non-admission items are excluded. Never rank pre-fee or unverified-fee prices ahead of confirmed all-in prices.
- **Compliance:** Respect `robots.txt` (e.g., never access Gametime `/*listings` or TickPick `/ajax/`), authentication boundaries, and anti-bot protections. Never bypass CAPTCHAs or WAFs.
- **Security:** Keep secrets in `.env` (server-side only). Validate all external URLs with `validate_marketplace_url()` and strip third-party affiliate params (`wsUser`).

## Key Commands
- **Start full app:** `./start.sh` (serves API + built frontend at `http://127.0.0.1:8000`)
- **Backend tests:** `cd backend && .venv/bin/pytest -v`
- **Frontend build & typecheck:** `cd frontend && npm run build`
- **Frontend unit tests:** `cd frontend && npm test`
- **Frontend dev server (hot reload):** `cd frontend && npm run dev` (proxies `/api` to `:8000`)

## Adding a New Marketplace Adapter
1. Add metadata & capability flags to `backend/app/marketplaces/registry.json`.
2. Subclass `MarketplaceAdapter` in `backend/app/marketplaces/<provider>.py` and implement `search_event_price`.
3. Register the adapter in `build_adapters()` inside `backend/app/marketplaces/manager.py`.
4. Add unit/contract tests in `backend/tests/` (including failure, timeout, non-ticket exclusion, and fee classification cases).
5. Update `MARKETPLACE_RESEARCH.md` and `INTEGRATION_STATUS.md`.
