from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator

from ..config import settings
from ..db import LocalDatabase, get_db
from ..models import (
    CanonicalEvent,
    ComparisonResult,
    MarketplaceSearchResult,
    ProviderHealth,
    SearchProgressState,
)
from ..normalizer import recompute_comparison_summary
from .base import MarketplaceAdapter
from .gametime import GametimeAdapter
from .official_apis import FallbackLinkAdapter, PartnerOAuthAdapter, SeatGeekAdapter, TicketmasterAdapter
from .tickpick import TickPickAdapter
from .ticketsmarter import TicketSmarterAdapter
from .vividseats import VividSeatsAdapter

logger = logging.getLogger(__name__)

REGISTRY_PATH = Path(__file__).resolve().parent / "registry.json"


def build_adapters(db: LocalDatabase | None = None) -> list[MarketplaceAdapter]:
    database = db or get_db()
    reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    adapters: list[MarketplaceAdapter] = []
    for meta in reg.get("marketplaces", []):
        mid = meta["id"]
        if mid == "vividseats":
            adapters.append(VividSeatsAdapter(meta, db=database))
        elif mid == "tickpick":
            adapters.append(TickPickAdapter(meta, db=database))
        elif mid == "ticketsmarter":
            adapters.append(TicketSmarterAdapter(meta, db=database))
        elif mid == "gametime":
            adapters.append(GametimeAdapter(meta, db=database))
        elif mid == "seatgeek":
            adapters.append(SeatGeekAdapter(meta, db=database))
        elif mid == "ticketmaster":
            adapters.append(TicketmasterAdapter(meta, db=database))
        elif mid == "stubhub":
            adapters.append(
                PartnerOAuthAdapter(
                    meta,
                    token_url="https://account.stubhub.com/oauth2/token",
                    search_url="https://api.stubhub.net/catalog/events",
                    client_id=settings.stubhub_client_id,
                    client_secret=settings.stubhub_client_secret,
                    db=database,
                )
            )
        elif mid == "viagogo":
            adapters.append(
                PartnerOAuthAdapter(
                    meta,
                    token_url="https://account.viagogo.com/oauth2/token",
                    search_url="https://api.viagogo.net/v2/search",
                    client_id=settings.viagogo_client_id,
                    client_secret=settings.viagogo_client_secret,
                    db=database,
                )
            )
        else:
            adapters.append(FallbackLinkAdapter(meta, db=database))
    return adapters


@dataclass
class ComparisonSession:
    comparison: ComparisonResult
    created_monotonic: float = field(default_factory=time.monotonic)
    task: asyncio.Task[None] | None = None
    subscribers: list[asyncio.Queue[dict]] = field(default_factory=list)
    events_log: list[dict] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class MarketplaceManager:
    """Manages adapters, concurrent comparison searches, deduplication, and SSE streaming."""

    def __init__(self, db: LocalDatabase | None = None) -> None:
        self.db = db or get_db()
        self.adapters: list[MarketplaceAdapter] = build_adapters(self.db)
        self.adapters_by_id: dict[str, MarketplaceAdapter] = {a.id: a for a in self.adapters}
        self._sessions: dict[str, ComparisonSession] = {}
        self._active_key_to_id: dict[tuple[str, int, bool], str] = {}

    def get_registry_meta(self) -> dict:
        return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))

    def get_all_health(self) -> list[ProviderHealth]:
        return [a.get_health_status() for a in self.adapters]

    def _prune_old_sessions(self) -> None:
        cutoff = time.monotonic() - 1800  # 30 min
        stale_ids = [sid for sid, sess in self._sessions.items() if sess.created_monotonic < cutoff]
        for sid in stale_ids:
            sess = self._sessions.pop(sid, None)
            if sess and sess.task and not sess.task.done():
                sess.task.cancel()
        self._active_key_to_id = {k: v for k, v in self._active_key_to_id.items() if v in self._sessions}

    async def start_comparison(
        self,
        canonical: CanonicalEvent,
        quantity: int = 1,
        require_adjacent: bool = True,
        force_refresh: bool = False,
    ) -> ComparisonResult:
        self._prune_old_sessions()
        dedup_key = (canonical.id, quantity, require_adjacent)

        # Deduplicate concurrent / recent fresh identical requests unless manual refresh requested
        if not force_refresh and dedup_key in self._active_key_to_id:
            existing_id = self._active_key_to_id[dedup_key]
            existing = self._sessions.get(existing_id)
            if existing and (time.monotonic() - existing.created_monotonic) < 45:
                return existing.comparison

        search_id = uuid.uuid4().hex[:12]
        initial_results: list[MarketplaceSearchResult] = [
            MarketplaceSearchResult(
                marketplace=a.id,
                marketplace_name=a.name,
                tier=a.tier,
                canonical_event_id=canonical.id,
                requested_quantity=quantity,
                require_adjacent=require_adjacent,
                progress_state=SearchProgressState.QUEUED,
                status=a.default_status,
                status_message=f"Queued to check {a.name}...",
                capabilities=a.get_capabilities(),
                purchase_url=a.get_search_url(canonical),
                purchase_url_type="search",
            )
            for a in self.adapters
        ]
        comp = ComparisonResult(
            search_id=search_id,
            canonical_event=canonical,
            requested_quantity=quantity,
            require_adjacent=require_adjacent,
            results=initial_results,
            marketplaces_total=len(initial_results),
            started_at=datetime.now(timezone.utc),
        )
        session = ComparisonSession(comparison=comp)
        self._sessions[search_id] = session
        self._active_key_to_id[dedup_key] = search_id
        session.task = asyncio.create_task(self._run_session(session, canonical, quantity, require_adjacent, force_refresh))
        return comp

    async def _broadcast(self, session: ComparisonSession, event_type: str, payload: dict) -> None:
        msg = {"event": event_type, "data": payload}
        async with session.lock:
            session.events_log.append(msg)
            for q in list(session.subscribers):
                await q.put(msg)

    async def _run_single_adapter(
        self,
        session: ComparisonSession,
        adapter: MarketplaceAdapter,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool,
        force_refresh: bool,
        sem: asyncio.Semaphore,
    ) -> None:
        async with sem:
            # Emit real "searching" transition before starting outbound request
            await self._update_result_state(session, adapter.id, SearchProgressState.SEARCHING, f"Checking {adapter.name}...")
            try:
                res = await asyncio.wait_for(
                    adapter.search_event_price(
                        canonical,
                        quantity=quantity,
                        require_adjacent=require_adjacent,
                        force_refresh=force_refresh,
                    ),
                    timeout=settings.request_timeout_sec + 4.0,
                )
            except asyncio.TimeoutError:
                res = adapter._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    status=adapter.default_status if not adapter.is_configured() else "temporarily_unavailable",  # type: ignore[arg-type]
                    message=f"{adapter.name} timed out; direct link provided",
                )
                res.progress_state = SearchProgressState.FAILED
                res.error_message = "Request timed out"
            except Exception as exc:
                res = adapter._base_result(
                    canonical,
                    quantity,
                    require_adjacent,
                    status="temporarily_unavailable",  # type: ignore[arg-type]
                    message=f"{adapter.name} encountered an unexpected error",
                )
                res.progress_state = SearchProgressState.FAILED
                res.error_message = str(exc)[:200]

            async with session.lock:
                for i, cur in enumerate(session.comparison.results):
                    if cur.marketplace == adapter.id:
                        session.comparison.results[i] = res
                        break
                recompute_comparison_summary(session.comparison)
                snapshot = session.comparison.model_dump(mode="json", by_alias=True)

            await self._broadcast(
                session,
                "marketplace_update",
                {"result": res.model_dump(mode="json", by_alias=True), "summary": snapshot},
            )

    async def _update_result_state(
        self,
        session: ComparisonSession,
        marketplace_id: str,
        state: SearchProgressState,
        message: str,
    ) -> None:
        async with session.lock:
            updated = None
            for cur in session.comparison.results:
                if cur.marketplace == marketplace_id:
                    cur.progress_state = state
                    cur.status_message = message
                    updated = cur.model_dump(mode="json", by_alias=True)
                    break
        if updated:
            await self._broadcast(session, "marketplace_status", {"result": updated})

    async def _run_session(
        self,
        session: ComparisonSession,
        canonical: CanonicalEvent,
        quantity: int,
        require_adjacent: bool,
        force_refresh: bool,
    ) -> None:
        t0 = time.monotonic()
        sem = asyncio.Semaphore(settings.max_concurrent_providers)
        await asyncio.gather(
            *[
                self._run_single_adapter(session, a, canonical, quantity, require_adjacent, force_refresh, sem)
                for a in self.adapters
            ],
            return_exceptions=True,
        )
        async with session.lock:
            recompute_comparison_summary(session.comparison)
            session.comparison.complete = True
            session.comparison.completed_at = datetime.now(timezone.utc)
            session.comparison.duration_ms = int((time.monotonic() - t0) * 1000)
            final_snapshot = session.comparison.model_dump(mode="json", by_alias=True)
        await self._broadcast(session, "complete", final_snapshot)

    def get_comparison(self, search_id: str) -> ComparisonResult | None:
        sess = self._sessions.get(search_id)
        return sess.comparison if sess else None

    async def refresh_comparison(self, search_id: str) -> ComparisonResult | None:
        sess = self._sessions.get(search_id)
        if not sess:
            return None
        comp = sess.comparison
        return await self.start_comparison(
            comp.canonical_event,
            quantity=comp.requested_quantity,
            require_adjacent=comp.require_adjacent,
            force_refresh=True,
        )

    async def stream_comparison(self, search_id: str) -> AsyncGenerator[str, None]:
        sess = self._sessions.get(search_id)
        if not sess:
            yield f"event: error\ndata: {json.dumps({'error': 'Comparison search not found'})}\n\n"
            return

        queue: asyncio.Queue[dict] = asyncio.Queue()
        async with sess.lock:
            # First replay snapshot & any already-emitted events cleanly
            initial_msg = {"event": "snapshot", "data": sess.comparison.model_dump(mode="json", by_alias=True)}
            already_complete = sess.comparison.complete
            if not already_complete:
                sess.subscribers.append(queue)

        yield f"event: {initial_msg['event']}\ndata: {json.dumps(initial_msg['data'])}\n\n"
        if already_complete:
            yield f"event: complete\ndata: {json.dumps(initial_msg['data'])}\n\n"
            return

        try:
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=25.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                if msg["event"] == "complete":
                    break
        finally:
            async with sess.lock:
                if queue in sess.subscribers:
                    sess.subscribers.remove(queue)


_manager: MarketplaceManager | None = None


def get_manager() -> MarketplaceManager:
    global _manager
    if _manager is None:
        _manager = MarketplaceManager()
    return _manager
