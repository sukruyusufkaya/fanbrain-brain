"""Beyin HTTP API'si (sözleşme `contracts/brain-api.yaml`).

Faz 1: /v1/health, /v1/events (Faz 1 olay türleri, `sync.HANDLERS`) ve hesap silme çalışır; okuma uçları
sonraki fazlarda açılır, o zamana kadar 501 döner. Henüz işlenmeyen olay türü 422 `unsupported_event` alır. Çalıştırma: `uvicorn brain.api.app:app --port 8390`.
"""

from __future__ import annotations

import hmac
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from neo4j import Driver
from neo4j.exceptions import ServiceUnavailable

from .. import invariants, knowledge, recall, sync
from ..config import MIN_SALT_LENGTH, MIN_TOKEN_LENGTH, Settings, load_settings
from ..db import detect, make_driver
from ..migrate import schema_version
from ..validation import InvalidEvent, validate_event

MAX_EVENTS = 500
_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str = "", **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra = status, code, detail, extra


def create_app(settings: Settings | None = None, driver: Driver | None = None) -> FastAPI:
    s = settings or load_settings()
    if len(s.service_token) < MIN_TOKEN_LENGTH:
        raise SystemExit(f"BRAIN_SERVICE_TOKEN en az {MIN_TOKEN_LENGTH} karakter olmalı")
    if len(s.hash_salt) < MIN_SALT_LENGTH:
        raise SystemExit(f"BRAIN_HASH_SALT en az {MIN_SALT_LENGTH} karakter olmalı")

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
        result = sync.BatchResult()
        for index, event in enumerate(items):
            try:
                validate_event(event, s)
                outcome = sync.apply_event(request.app.state.driver, s, event)
            except (InvalidEvent, sync.SyncError) as exc:
                # Öncekiler uygulanmış kalır; Backend bu sıradan yeniden dener.
                raise ApiError(422, exc.code, exc.detail, failedAt=index,
                               applied=result.applied, skipped=result.skipped) from exc
            if outcome == sync.APPLIED:
                result.applied += 1
            else:
                result.skipped += 1
        return JSONResponse(content={"applied": result.applied, "skipped": result.skipped})

    @app.delete("/v1/fans/{user_id}", dependencies=[Depends(require_token)])
    def delete_fan(user_id: str, request: Request) -> JSONResponse:
        if not _UUID.match(user_id):
            raise ApiError(422, "invalid_request", "userId uuid olmalı")
        with request.app.state.driver.session(database=s.neo4j_database) as sess:
            removed = sess.execute_write(sync.delete_fan, user_id, s)
        return JSONResponse(content={"removed": removed})

    @app.post("/v1/recall", dependencies=[Depends(require_token)])
    async def recall_memories(request: Request) -> JSONResponse:
        try:
            query = recall.parse_query(await request.json(), s)
        except ValueError as exc:
            raise ApiError(422, "invalid_request", "gövde JSON olmalı") from exc
        except recall.RecallError as exc:
            raise ApiError(422, exc.code, exc.detail) from exc
        if query is None:
            return JSONResponse(content={"items": []})
        with request.app.state.driver.session(database=s.neo4j_database) as sess:
            items = sess.execute_read(recall.recall, query, s)
        return JSONResponse(content={"items": items})

    @app.post("/v1/knowledge/search", dependencies=[Depends(require_token)])
    async def search_knowledge(request: Request) -> JSONResponse:
        try:
            query = knowledge.parse_query(await request.json(), s)
        except ValueError as exc:
            raise ApiError(422, "invalid_request", "gövde JSON olmalı") from exc
        except knowledge.KnowledgeError as exc:
            raise ApiError(422, exc.code, exc.detail) from exc
        with request.app.state.driver.session(database=s.neo4j_database) as sess:
            items = sess.execute_read(knowledge.search, query, s)
        return JSONResponse(content={"items": items})

    def not_implemented(phase: str):
        def handler() -> None:
            raise ApiError(501, "not_implemented", f"{phase}'te açılır")
        return handler

    for method, path, phase in (
        ("post", "/v1/fans/{user_id}/forget", "Faz 6"),
        ("get", "/v1/fans/{user_id}/export", "Faz 6"),
    ):
        getattr(app, method)(path, dependencies=[Depends(require_token)])(not_implemented(phase))

    return app


def __getattr__(name: str):  # `uvicorn brain.api.app:app` tembel kurulum; içe aktarmada .env zorunlu olmasın
    if name == "app":
        return create_app()
    raise AttributeError(name)
