"""R5 A4 opt-in HTTP boundary: existing web session, Origin, CSRF, principal, shop.

Registered only when explicitly enabled; reuse the M3 web session cookie and the
existing principal/role/shop grants. No business write in this module.
"""

from collections.abc import Callable
from typing import Any, cast
from uuid import uuid4

import psycopg
from fastapi import APIRouter, FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from commerceops.application.replenishment.contracts import WebActor, WebFailure
from commerceops.infrastructure.database import connect
from commerceops.infrastructure.replenishment_repository import has_capability
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import (
    SessionStore,
    json_native,
    now,
)

COOKIE = "commerceops_session"
PREFIX = "/api/v5/"
HEADERS = {"Cache-Control": "no-store", "Vary": "Cookie, Origin"}
SAFE_MESSAGES = {
    "SESSION_INVALID": "会话无效，请重新登录",
    "ACCESS_DENIED": "当前身份无此操作权限",
    "ORIGIN_DENIED": "请求来源不允许",
    "CSRF_INVALID": "请求校验失败，请刷新",
    "RESOURCE_NOT_FOUND": "无法访问该资源",
    "SERVICE_UNAVAILABLE": "服务暂不可用，请核实原请求",
}
STATUS = {
    "SESSION_INVALID": 401,
    "ACCESS_DENIED": 403,
    "ORIGIN_DENIED": 403,
    "CSRF_INVALID": 403,
    "RESOURCE_NOT_FOUND": 404,
    "SERVICE_UNAVAILABLE": 503,
}
ROLES = ("operator", "approver")


def failure(code: str) -> JSONResponse:
    status = STATUS.get(code, 503)
    if code not in STATUS:
        code = "SERVICE_UNAVAILABLE"
    return JSONResponse(
        {
            "schema_version": "r5-action-v1",
            "server_time": None,
            "trace_id": str(uuid4()),
            "error": {
                "code": code,
                "safe_message": SAFE_MESSAGES.get(code, "请求未能完成"),
                "retryable": False,
            },
        },
        status_code=status,
        headers=HEADERS,
    )


def ok(data: dict[str, Any], *, server_time: Any = None) -> JSONResponse:
    return JSONResponse(
        json_native(
            {
                "schema_version": "r5-action-v1",
                "server_time": server_time,
                "trace_id": str(uuid4()),
                **data,
            }
        ),
        headers=HEADERS,
    )


def shop_grants(db: Any, actor: WebActor) -> list[dict[str, Any]]:
    rows = db.execute(
        """SELECT g.shop_id,g.role,s.timezone,s.currency FROM business.principal_role_shop_grants g
        JOIN business.principal_shop_scopes sc ON sc.organization_id=g.organization_id
        AND sc.shop_id=g.shop_id AND sc.principal_id=g.principal_id
        JOIN business.shops s ON s.id=g.shop_id AND s.organization_id=g.organization_id
        WHERE g.organization_id=%s AND g.principal_id=%s AND g.enabled AND sc.enabled
        ORDER BY g.shop_id,g.role""",
        (actor.organization_id, actor.principal_id),
    ).fetchall()
    return [
        {
            "shop_id": row["shop_id"],
            "role": row["role"],
            "timezone": row["timezone"],
            "currency": row["currency"],
        }
        for row in rows
    ]


def _context(config: WebConfig, actor: WebActor) -> JSONResponse:
    try:
        with connect(config.database) as db:
            grants = shop_grants(db, actor)
            stamp = now(db)
        return ok(
            {
                "identity_mode": "session",
                "principal": {
                    "principal_id": actor.principal_id,
                    "organization_id": actor.organization_id,
                    "auth_version": actor.auth_version,
                },
                "shops": grants,
            },
            server_time=stamp,
        )
    except WebFailure as error:
        return failure(error.code)
    except (psycopg.Error, OSError, ValueError):
        return failure("SERVICE_UNAVAILABLE")


def _router(config: WebConfig) -> APIRouter:
    router = APIRouter(prefix="/api/v5/r5")

    @router.get("/actions/context")
    def context(request: Request) -> JSONResponse:
        return _context(config, cast(WebActor, request.state.r5_actor))

    return router


def _boundary(config: WebConfig, sessions: SessionStore) -> Callable[..., Any]:
    async def guarded(request: Request, call_next: Any) -> Response:
        if not request.url.path.startswith(PREFIX):
            return cast(Response, await call_next(request))
        try:
            origin = request.headers.get("origin")
            if origin is not None and origin not in config.origins:
                raise WebFailure("ORIGIN_DENIED", 403)
            if config.transport_mode == "https" and request.url.scheme != "https":
                raise WebFailure("ORIGIN_DENIED", 403)
            if request.method == "OPTIONS":
                if origin not in config.origins:
                    raise WebFailure("ORIGIN_DENIED", 403)
                response: Response = JSONResponse(None, status_code=204, headers=HEADERS)
                response.headers["Access-Control-Allow-Origin"] = str(origin)
                response.headers["Access-Control-Allow-Credentials"] = "true"
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-CSRF-Token"
                return response
            token = request.cookies.get(COOKIE)
            actor = await run_in_threadpool(sessions.authenticate, token)
            request.state.r5_actor = actor

            def permitted() -> None:
                with connect(config.database) as db:
                    if not any(has_capability(db, actor, role) for role in ROLES):
                        raise WebFailure("ACCESS_DENIED", 403)

            await run_in_threadpool(permitted)
            if request.method not in ("GET", "HEAD"):
                if origin not in config.origins:
                    raise WebFailure("ORIGIN_DENIED", 403)
                await run_in_threadpool(
                    sessions.check_csrf, token, request.headers.get("x-csrf-token")
                )
            response = cast(Response, await call_next(request))
        except WebFailure as error:
            response = failure(error.code)
        except (psycopg.Error, OSError, ValueError):
            response = failure("SERVICE_UNAVAILABLE")
        if request.headers.get("origin") in config.origins:
            response.headers["Access-Control-Allow-Origin"] = request.headers["origin"]
            response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers.update(HEADERS)
        return response

    return guarded


def install_r5(app: FastAPI, config: WebConfig) -> None:
    app.include_router(_router(config))
    app.middleware("http")(_boundary(config, SessionStore(config)))
