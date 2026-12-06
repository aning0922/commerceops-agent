"""R5 A4 opt-in HTTP boundary: existing web session, Origin, CSRF, principal, shop.

Registered only when explicitly enabled; reuse the M3 web session cookie and the
existing principal/role/shop grants. No business write in this module.
"""

import json
from collections.abc import Callable
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, FastAPI, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from commerceops.application.r5 import actions as dto
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as ledger_dto
from commerceops.application.r5.agent.contracts import AgentResult
from commerceops.application.r5.agent.http_contracts import AgentTurnRequest, AgentTurnResponse
from commerceops.application.r5.agent.loop import run_turn
from commerceops.application.r5.store import R5LedgerStore
from commerceops.application.replenishment.contracts import WebActor, WebFailure
from commerceops.application.v4_demo.contracts import Contract
from commerceops.infrastructure.database import connect
from commerceops.infrastructure.r5_actions import R5ActionsStore
from commerceops.infrastructure.r5_agent_runtime import AgentUnavailable, ModelNotEnabled
from commerceops.infrastructure.replenishment_repository import has_capability
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import (
    SessionStore,
    json_native,
    now,
    role_scope,
)

if TYPE_CHECKING:
    from commerceops.infrastructure.r5_agent_runtime import R5AgentRuntime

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
    "MODEL_NOT_ENABLED": "模型端口未启用，请核实配置",
    "REPORT_TOO_LARGE": "对账数据超出单次上限，请缩小期间或分批查询",
}
STATUS = {
    "SESSION_INVALID": 401,
    "ACCESS_DENIED": 403,
    "ORIGIN_DENIED": 403,
    "CSRF_INVALID": 403,
    "RESOURCE_NOT_FOUND": 404,
    "DRAFT_EXPIRED": 410,
    "DRAFT_ALREADY_DECIDED": 409,
    "DRAFT_TAMPERED": 409,
    "VERSION_CONFLICT": 409,
    "STALE_SOURCE": 409,
    "IDEMPOTENCY_CONFLICT": 409,
    "CONCURRENT_CONFLICT": 409,
    "OPEN_ITEM_CONFLICT": 409,
    "INVALID_REQUEST": 422,
    "REPORT_TOO_LARGE": 422,
    "SERVICE_UNAVAILABLE": 503,
    "MODEL_NOT_ENABLED": 503,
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


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


async def _command(request: Request, model: type[Contract]) -> Any:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise dto.ActionRejected("INVALID_REQUEST")
    data = await request.body()
    if len(data) > 65536:
        raise dto.ActionRejected("INVALID_REQUEST")
    try:
        json.loads(
            data,
            object_pairs_hook=_unique,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        return model.model_validate_json(data)
    except (ValueError, UnicodeError, RecursionError, ValidationError):
        raise dto.ActionRejected("INVALID_REQUEST") from None


def _identifier(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise dto.ActionRejected("RESOURCE_NOT_FOUND") from None


def _rejected(fn: Callable[[], JSONResponse]) -> JSONResponse:
    try:
        return fn()
    except dto.ActionRejected as error:
        return failure(error.code)
    except ledger_dto.LedgerRejected as error:
        return failure(error.code)
    except WebFailure as error:
        return failure(error.code)
    except (psycopg.Error, OSError, ValueError):
        return failure("SERVICE_UNAVAILABLE")


def _agent_ok(body: AgentTurnResponse) -> JSONResponse:
    return JSONResponse(json_native(body.model_dump(mode="json")), headers=HEADERS)


def _agent_shop(
    config: WebConfig, actor: WebActor, shop_key: str
) -> tuple[dict[str, Any], datetime]:
    """解析请求店铺并复核当前角色；不存在 404，存在但无授权 403。"""

    with connect(config.database) as db:
        row = db.execute(
            """SELECT id,adapter_kind,external_shop_key,timezone,currency,environment
            FROM business.shops WHERE organization_id=%s AND external_shop_key=%s
            AND adapter_kind='mock'""",
            (actor.organization_id, shop_key),
        ).fetchone()
        if row is None:
            raise dto.ActionRejected("RESOURCE_NOT_FOUND")
        if not any(role_scope(db, actor, row["id"], role) for role in ("operator", "approver")):
            raise dto.ActionRejected("ACCESS_DENIED")
        return row, now(db)


async def _agent_turn(
    config: WebConfig,
    runtime: "R5AgentRuntime",
    actor: WebActor,
    command: AgentTurnRequest,
) -> JSONResponse:
    try:
        row, stamp = await run_in_threadpool(_agent_shop, config, actor, command.shop_key)
    except dto.ActionRejected as error:
        return failure(error.code)
    except (psycopg.Error, OSError, ValueError):
        return failure("SERVICE_UNAVAILABLE")
    try:
        fixture = runtime.fixture()
    except AgentUnavailable:
        return failure("SERVICE_UNAVAILABLE")
    except (OSError, ValueError):
        return failure("SERVICE_UNAVAILABLE")
    # 合成夹具与业务店铺必须同源同币种同时区；不一致时 fail-closed。
    if (
        row["adapter_kind"] != "mock"
        or row["environment"] not in ("mock", "test")
        or row["external_shop_key"] != fixture.source.shop_id
        or row["currency"] != fixture.source.currency
        or row["timezone"] != fixture.source.timezone
    ):
        return failure("SERVICE_UNAVAILABLE")
    try:
        context = runtime.context(actor, command)
        registry = runtime.registry()
        chooser = runtime.chooser(context, registry)
    except ModelNotEnabled:
        return failure("MODEL_NOT_ENABLED")
    except AgentUnavailable:
        return failure("SERVICE_UNAVAILABLE")
    except (OSError, ValueError):
        return failure("SERVICE_UNAVAILABLE")
    identity = runtime.identity(config.database, actor, row["id"])
    try:
        outcome = await run_turn(context, chooser, identity, registry, run_id=uuid4())
        body = AgentTurnResponse.from_result(
            AgentResult.from_agent_outcome(outcome),
            server_time=stamp,
            trace_id=uuid4(),
        )
    except Exception:
        # 引擎已把常规失败收敛为 status；此处只处理装配/校验异常。
        return failure("SERVICE_UNAVAILABLE")
    return _agent_ok(body)


def _router(
    config: WebConfig,
    store: R5ActionsStore,
    agent: "R5AgentRuntime | None",
) -> APIRouter:
    router = APIRouter(prefix="/api/v5/r5")

    def actor(request: Request) -> WebActor:
        return cast(WebActor, request.state.r5_actor)

    @router.get("/actions/context")
    def context(request: Request) -> JSONResponse:
        return _context(config, actor(request))

    @router.post("/agent/turns")
    async def agent_turn(request: Request) -> JSONResponse:
        try:
            command = await _command(request, AgentTurnRequest)
        except dto.ActionRejected as error:
            return failure(error.code)
        if agent is None or not agent.enabled:
            return failure("MODEL_NOT_ENABLED")
        return await _agent_turn(config, agent, actor(request), command)

    @router.post("/actions/drafts")
    async def create_draft(request: Request) -> JSONResponse:
        try:
            command = await _command(request, dto.CreateDraftRequest)
        except dto.ActionRejected as error:
            return failure(error.code)
        return _rejected(
            lambda: ok(
                {"draft": store.create_draft(actor(request), command).model_dump(mode="json")}
            )
        )

    @router.get("/actions/drafts/{draft_id}")
    def read_draft(request: Request, draft_id: str) -> JSONResponse:
        return _rejected(
            lambda: ok(
                {
                    "draft": store.draft(actor(request), _identifier(draft_id)).model_dump(
                        mode="json"
                    )
                }
            )
        )

    @router.post("/actions/drafts/{draft_id}/confirm")
    async def confirm(request: Request, draft_id: str) -> JSONResponse:
        try:
            path = _identifier(draft_id)
            command = await _command(request, dto.ConfirmRequest)
        except dto.ActionRejected as error:
            return failure(error.code)
        if command.draft_id != path:
            return failure("INVALID_REQUEST")
        return _rejected(
            lambda: ok({"receipt": store.confirm(actor(request), command).model_dump(mode="json")})
        )

    @router.get("/actions/confirmations/{request_key}")
    def confirmation(request: Request, request_key: str) -> JSONResponse:
        def lookup() -> JSONResponse:
            value = store.lookup(actor(request), _identifier(request_key))
            return ok(
                {
                    "status": value.status,
                    "receipt": value.receipt.model_dump(mode="json")
                    if value.receipt is not None
                    else None,
                }
            )

        return _rejected(lookup)

    @router.get("/ledger/reconciliation")
    def reconciliation(
        request: Request,
        shop_key: str = "",
        period_from: str = "",
        period_to: str = "",
    ) -> JSONResponse:
        def load() -> JSONResponse:
            if not shop_key or not period_from or not period_to:
                raise dto.ActionRejected("INVALID_REQUEST")
            try:
                start = date.fromisoformat(period_from)
                end = date.fromisoformat(period_to)
            except ValueError:
                raise dto.ActionRejected("INVALID_REQUEST") from None
            if start > end:
                raise dto.ActionRejected("INVALID_REQUEST")
            row, stamp = _agent_shop(config, actor(request), shop_key)
            ledger_store = R5LedgerStore(config.database)
            report = compute.reconcile(
                shop_key=shop_key,
                period_from=start,
                period_to=end,
                timezone=row["timezone"],
                currency=row["currency"],
                lines=ledger_store.settlement_lines(row["id"]),
                costs=ledger_store.cost_records(row["id"]),
                shipments=ledger_store.shipments(row["id"]),
            )
            return ok({"reconciliation": report.model_dump(mode="json")}, server_time=stamp)

        return _rejected(load)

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


def install_r5(
    app: FastAPI,
    config: WebConfig,
    store: R5ActionsStore | None = None,
    *,
    agent: "R5AgentRuntime | None" = None,
) -> None:
    app.include_router(_router(config, store or R5ActionsStore(config.database), agent))
    app.middleware("http")(_boundary(config, SessionStore(config)))
