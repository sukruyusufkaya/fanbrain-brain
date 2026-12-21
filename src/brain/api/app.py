"""Beyin HTTP API'si (sözleşme `contracts/brain-api.yaml`).

Faz 0: /v1/health ve /v1/events doğrulaması çalışır; olay işleyicileri ve okuma uçları sonraki fazlarda açılır,
o zamana kadar 501 döner. Çalıştırma: `uvicorn brain.api.app:app --port 8390`.
"""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from neo4j import Driver
from neo4j.exceptions import ServiceUnavailable

from .. import invariants
from ..config import MIN_TOKEN_LENGTH, Settings, load_settings
from ..db import detect, make_driver
from ..migrate import schema_version
from ..validation import InvalidEvent, validate_event

MAX_EVENTS = 500


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str = "", **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra


def create_app(settings: Settings | None = None, driver: Driver | None = None) -> FastAPI:
    s = settings or load_settings()
    if len(s.service_token) < MIN_TOKEN_LENGTH:
        raise SystemExit(f"BRAIN_SERVICE_TOKEN en az {MIN_TOKEN_LENGTH} karakter olmalı")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        own = driver is None
        app.state.driver = driver or make_driver(s)
        yield
        if own:
            app.state.driver.close()

    app = FastAPI(title="FanBrain Beyin", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        body = {"error": exc.code, **({"detail": exc.detail} if exc.detail else {}), **exc.extra}
        return JSONResponse(status_code=exc.status, content=body)

    def authorized(token: str | None) -> bool:
        return token is not None and hmac.compare_digest(token.encode(), s.service_token.encode())

    def require_token(x_service_token: str | None = Header(default=None)) -> None:
        if not authorized(x_service_token):
            raise ApiError(401, "unauthorized")

    @app.get("/v1/health")
    def health(request: Request, deep: bool = False,
               x_service_token: str | None = Header(default=None)) -> JSONResponse:
        if deep and not authorized(x_service_token):
            raise ApiError(401, "unauthorized")
        try:
            with request.app.state.driver.session(database=s.neo4j_database) as sess:
                caps = detect(sess)
                body: dict[str, Any] = {
                    "status": "ok",
                    "neo4j": {"version": caps.version, "edition": caps.edition},
                    "schemaVersion": schema_version(sess),
                    "embedding": {"model": s.embedding_model, "dim": s.embedding_dim},
                }
                if deep:
                    body["violations"] = invariants.violations(sess, s)
                    if body["violations"]:
                        body["status"] = "degraded"
        except ServiceUnavailable:
            return JSONResponse(status_code=503, content={"status": "down", "error": "neo4j_unavailable"})
        return JSONResponse(content=body)

    @app.post("/v1/events", dependencies=[Depends(require_token)])
    async def events(request: Request) -> JSONResponse:
        body = await request.json()
        items = body.get("events") if isinstance(body, dict) else None
        if not isinstance(items, list) or not items:
            raise ApiError(422, "invalid_request", "gövde {events: [...]} olmalı")
        if len(items) > MAX_EVENTS:
            raise ApiError(422, "invalid_request", f"en çok {MAX_EVENTS} olay")
        for index, event in enumerate(items):
            try:
                validate_event(event, s)
            except InvalidEvent as exc:
                raise ApiError(422, exc.code, exc.detail, failedAt=index) from exc
        # Faz 1: olay işleyicileri. O zamana kadar geçerli olaylar da uygulanmaz.
        raise ApiError(501, "not_implemented", f"{len(items)} olay geçerli; işleyiciler Faz 1'de")

    def not_implemented(phase: str):
        def handler() -> None:
            raise ApiError(501, "not_implemented", f"{phase}'te açılır")
        return handler

    for method, path, phase in (
        ("post", "/v1/recall", "Faz 3"),
        ("post", "/v1/knowledge/search", "Faz 5"),
        ("post", "/v1/fans/{user_id}/forget", "Faz 3"),
        ("delete", "/v1/fans/{user_id}", "Faz 1"),
        ("get", "/v1/fans/{user_id}/export", "Faz 3"),
    ):
        getattr(app, method)(path, dependencies=[Depends(require_token)])(not_implemented(phase))

    return app


def __getattr__(name: str):  # `uvicorn brain.api.app:app` tembel kurulum; içe aktarmada .env zorunlu olmasın
    if name == "app":
        return create_app()
    raise AttributeError(name)
