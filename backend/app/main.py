from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import REPO_ROOT, settings
from .db import get_db
from .espn_client import get_espn_client
from .marketplaces.manager import get_manager
from .models import (
    CanonicalEvent,
    CompareRequest,
    ComparisonResult,
    ProviderHealth,
    SearchResponse,
)
from .security import sanitize_query

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db = get_db()
    pruned = db.cache_prune()
    logger.info("TicketCompare backend started (pruned %d expired cache rows)", pruned)
    # Warm up adapter manager
    get_manager()
    yield
    db.close()


app = FastAPI(
    title="TicketCompare API",
    version="0.1.0",
    description="Sports ticket price comparison & canonical event aggregation API",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Accept"],
)


@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.get("/api/health")
async def health():
    mgr = get_manager()
    configured_count = sum(1 for a in mgr.adapters if a.is_configured())
    return {
        "status": "ok",
        "service": "ticketcompare",
        "version": "0.1.0",
        "marketplacesTotal": len(mgr.adapters),
        "marketplacesConfigured": configured_count,
    }


@app.get("/api/marketplaces")
async def list_marketplaces():
    return get_manager().get_registry_meta()


@app.get("/api/marketplaces/status", response_model=list[ProviderHealth])
async def marketplaces_status():
    return get_manager().get_all_health()


@app.get("/api/events/featured", response_model=list[CanonicalEvent])
async def featured_events(limit: int = Query(default=6, ge=1, le=20)):
    return await get_espn_client().get_featured_events(limit=limit)


@app.get("/api/events/search", response_model=SearchResponse)
async def search_events(
    q: str = Query(..., min_length=1, max_length=160, description="Natural-language sporting event query"),
    limit: int = Query(default=15, ge=1, le=40),
):
    cleaned = sanitize_query(q)
    if not cleaned:
        raise HTTPException(status_code=400, detail="Search query must not be empty.")
    t0 = time.monotonic()
    events, parsed, cached = await get_espn_client().search_events(cleaned, limit=limit)
    latency_ms = int((time.monotonic() - t0) * 1000)
    return SearchResponse(
        query=cleaned,
        parsed=parsed.to_dict(),
        events=events,
        total=len(events),
        cached=cached,
        latency_ms=latency_ms,
    )


@app.get("/api/events/{event_id}", response_model=CanonicalEvent)
async def get_event(event_id: str):
    ev = get_db().get_canonical_event(event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found in local store. Search for the event first.")
    return ev


@app.get("/api/events/{event_id}/listings")
async def get_event_listings(
    event_id: str,
    quantity: int = Query(default=1, ge=1, le=8),
):
    ev = get_db().get_canonical_event(event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found.")
    vs = get_manager().adapters_by_id.get("vividseats")
    if not vs:
        return {"eventId": event_id, "listings": []}
    res = await vs.search_event_price(ev, quantity=quantity)
    return {
        "eventId": event_id,
        "marketplace": "vividseats",
        "note": "Sample top-deal highlights from Vivid Seats SSR (not full seat-level inventory; quantity unverified).",
        "listings": [l.model_dump(mode="json", by_alias=True) for l in res.eligible_listings],
    }


@app.post("/api/compare", response_model=ComparisonResult)
async def start_compare(req: CompareRequest):
    ev = get_db().get_canonical_event(req.event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Event not found. Search for the event first.")
    return await get_manager().start_comparison(
        ev,
        quantity=req.quantity,
        require_adjacent=req.require_adjacent,
        force_refresh=False,
    )


@app.get("/api/compare/{search_id}", response_model=ComparisonResult)
async def get_compare(search_id: str):
    comp = get_manager().get_comparison(search_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Comparison search expired or not found.")
    return comp


@app.get("/api/compare/{search_id}/stream")
async def stream_compare(search_id: str):
    if not get_manager().get_comparison(search_id):
        raise HTTPException(status_code=404, detail="Comparison search expired or not found.")
    return StreamingResponse(
        get_manager().stream_comparison(search_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/compare/{search_id}/refresh", response_model=ComparisonResult)
async def refresh_compare(search_id: str):
    comp = await get_manager().refresh_comparison(search_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Comparison search expired or not found.")
    return comp


# ---------------------------------------------------------------------------
# Serve built React SPA when present (single-command production run!)
# ---------------------------------------------------------------------------

FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        target = (FRONTEND_DIST / full_path).resolve()
        if target.is_file() and str(target).startswith(str(FRONTEND_DIST.resolve())):
            return FileResponse(str(target))
        index_html = FRONTEND_DIST / "index.html"
        if index_html.exists():
            return FileResponse(str(index_html))
        return JSONResponse({"status": "frontend_not_built", "hint": "Run frontend build first"})
