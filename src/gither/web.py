"""REST and server-rendered exploration console for a verified Gither index."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from .retrieval import DEFAULT_QUERY_DEPTH, MAX_QUERY_DEPTH, graph_query, load_index, pattern_bundle, search, verify_bundle
from .auth import ChallengeAuth
from .knowledge import verify_index
from .journal import ReceiptJournal
from .receipts import Receipt


_IndexLoader = Callable[[], dict[str, Any]]


def create_app(index_path: Path) -> FastAPI:
    """Create a read-only console bound to one already verified index export."""
    app = FastAPI(title="Gither", version="0.2.0")
    templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
    auth = ChallengeAuth()
    journal = ReceiptJournal(index_path.parent / "receipts.jsonl")

    def index() -> dict[str, Any]:
        """Return the verified index, or answer 503 if it is missing or invalid."""
        try:
            return load_index(index_path)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    _add_api_routes(app, index, auth, journal)
    _add_graph_routes(app, index)
    _add_page_routes(app, index, templates, journal)
    return app


def _add_api_routes(app: FastAPI, index: _IndexLoader, auth: ChallengeAuth, journal: ReceiptJournal) -> None:
    """Register the JSON API: health, challenge auth, search, bundles and review receipts."""

    @app.get("/healthz")
    def health() -> dict[str, str]:
        """Report liveness and the root of the served index."""
        value = index()
        return {"status": "ok", "index_root": value["root"]}

    @app.post("/v1/auth/challenge")
    def auth_challenge(payload: dict[str, str]) -> dict[str, str | int]:
        """Issue a single-use signing challenge for ``actor_pub``."""
        actor = payload.get("actor_pub", "")
        if not actor:
            raise HTTPException(status_code=422, detail="actor_pub is required")
        return auth.issue(actor)

    @app.post("/v1/auth/verify")
    def auth_verify(payload: dict[str, str]) -> dict[str, str | int]:
        """Exchange a signed challenge for a short-lived session token."""
        session = auth.verify(
            actor_pub=payload.get("actor_pub", ""), nonce=payload.get("nonce", ""),
            signature=payload.get("signature", ""),
        )
        if session is None:
            raise HTTPException(status_code=401, detail="invalid or expired challenge signature")
        return {"token": session.token, "actor_pub": session.actor_pub, "expires_at": session.expires_at}

    @app.get("/v1/search")
    def api_search(q: str = Query(min_length=1), limit: int = Query(default=10, ge=1, le=50),
                   language: str | None = None, license_name: str | None = Query(default=None, alias="license")) -> dict[str, Any]:
        """Return lexical candidates from the verified index."""
        value = index()
        return {"index_root": value["root"], "results": search(value, q, limit=limit, language=language, license_name=license_name)}

    @app.get("/v1/bundles/{atom_id}")
    def api_bundle(atom_id: str) -> dict[str, Any]:
        """Return the pattern bundle for one atom."""
        value = index()
        try:
            bundle = pattern_bundle(value, atom_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown atom") from exc
        return bundle

    @app.get("/v1/bundles/{atom_id}/verify")
    def api_verify_bundle(atom_id: str) -> dict[str, Any]:
        """Build the bundle for one atom and verify it against the index."""
        value = index()
        try:
            bundle = pattern_bundle(value, atom_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown atom") from exc
        return {"valid": verify_bundle(bundle, value), "bundle_id": bundle["bundle_id"], "index_root": value["root"]}

    @app.post("/v1/reviews")
    def submit_review(payload: dict[str, Any], request: Request) -> dict[str, str]:
        """Journal a review receipt signed by the session's actor for the current index root."""
        token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        actor = auth.actor(token)
        if actor is None:
            raise HTTPException(status_code=401, detail="valid Pulse-key session required")
        try:
            receipt = Receipt.from_record(dict(payload.get("receipt", {})))
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=422, detail="invalid review receipt") from exc
        if receipt.kind != "review" or receipt.actor_pub != actor or receipt.index_root != index()["root"]:
            raise HTTPException(status_code=403, detail="review actor or index root mismatch")
        return {"receipt_cid": journal.append(receipt)}


def _add_graph_routes(app: FastAPI, index: _IndexLoader) -> None:
    """Register the graph queries: find-references (callers/callees), dependents, ancestry and dependencies."""

    @app.get("/v1/atoms/{atom_id}/{query}")
    def api_graph_query(atom_id: str, query: Literal["callers", "callees", "dependents", "ancestry", "dependencies"],
                        depth: int = Query(default=DEFAULT_QUERY_DEPTH, ge=1, le=MAX_QUERY_DEPTH)) -> dict[str, Any]:
        """Answer one graph query for one atom; 404 for an unknown atom, 422 outside the depth window."""
        value = index()
        try:
            return graph_query(value, query, atom_id, depth=depth)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown atom") from exc


def _add_page_routes(app: FastAPI, index: _IndexLoader, templates: Jinja2Templates, journal: ReceiptJournal) -> None:
    """Register the server-rendered console pages."""

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        """Render atom, implementation and edge counts of the index."""
        value = index()
        return templates.TemplateResponse(request, "dashboard.html", {
            "index": value, "atom_count": len(value.get("atoms", [])),
            "implementation_count": len(value.get("implementations", [])), "edge_count": len(value.get("edges", [])),
        })

    @app.get("/search", response_class=HTMLResponse)
    def search_page(request: Request, q: str = "") -> HTMLResponse:
        """Render the search page, with results when ``q`` is given."""
        value = index()
        return templates.TemplateResponse(request, "search.html", {
            "index": value, "query": q, "results": search(value, q) if q else [],
        })

    @app.get("/partials/search", response_class=HTMLResponse)
    def search_partial(request: Request, q: str = "") -> HTMLResponse:
        """Render only the result list, for in-page search updates."""
        value = index()
        return templates.TemplateResponse(request, "search-results.html", {
            "index": value, "query": q, "results": search(value, q) if q else [],
        })

    @app.get("/bundles/{atom_id}", response_class=HTMLResponse)
    def bundle_page(request: Request, atom_id: str) -> HTMLResponse:
        """Render one atom's pattern bundle."""
        value = index()
        try:
            bundle = pattern_bundle(value, atom_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown atom") from exc
        return templates.TemplateResponse(request, "bundle.html", {"index": value, "bundle": bundle})

    @app.get("/operations", response_class=HTMLResponse)
    def operations(request: Request) -> HTMLResponse:
        """Render whether the served index passes verification."""
        value = index()
        return templates.TemplateResponse(request, "operations.html", {
            "index": value, "valid": not bool(verify_index(value)),
        })

    @app.get("/review", response_class=HTMLResponse)
    def review(request: Request) -> HTMLResponse:
        """Render the verified receipts journalled for the current index root."""
        value = index()
        return templates.TemplateResponse(request, "review.html", {
            "index": value, "receipts": journal.receipts(index_root=value["root"]),
        })
