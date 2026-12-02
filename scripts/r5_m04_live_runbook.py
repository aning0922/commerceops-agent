"""M-04L 端点真实运行形态运行器：uvicorn + PostgreSQL + Web 会话/CSRF + Agent 部署配置。

默认 `offline_stub`：真实 uvicorn 进程 + 新测试库，调 `POST /api/v5/r5/agent/turns` 并落盘
证据。`live` 模式只构造 live 部署；若 U-01 窗口非 ACTIVE 直接由端点 503（本批负例），
若窗口 ACTIVE 且未显式 `--live-execute` 则拒绝发请求，保证零真实模型调用。

不写生产库、不落 key/提示词、不 push。自有 PG 容器/卷与证据目录均在 `runtime/`（gitignore）。
"""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import psycopg
from commerceops.adapters.model_explanation.tool_ledger import U01Grant, load_grant
from commerceops.application.replenishment.security import password_hash
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.r5_agent_config import R5AgentDeployment
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import SessionStore
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/r5/agent/commerce-v1"
GOLDEN = ROOT / "tests/fixtures/r5"
RUNTIME = ROOT / "runtime/r5_m04_live"
EVIDENCE = RUNTIME / "evidence"
SESSION_COOKIE = "commerceops_session"
TURNS_PATH = "/api/v5/r5/agent/turns"
PG_IMAGE = "commerceops-m3-pgvector:8ee1df0-v1"
PG_CONTAINER = "r5m04l-pg"
PG_VOLUME = "r5m04l-pgdata"
PG_PORT = 55444
QUESTION = "分析 2026-10 期间的利润与库存状况"
SHOP_KEY = "shop-a"
PERIOD_FROM = "2026-10-01"
PERIOD_TO = "2026-10-31"
EVIDENCE_SCHEMA = "r5-m04-live-runbook-v1"


class RunbookError(RuntimeError):
    """运行器固定错误；不回显连接串/密码/路径原文。"""


@dataclass(frozen=True)
class Harness:
    owner: DatabaseSettings
    config: WebConfig
    token: str
    csrf: str
    login: str


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _write_private(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
    return path


def build_agent_deployment(
    *,
    model_mode: str,
    grant: Path | None = None,
    key_file: Path | None = None,
    pricing: Path | None = None,
    ledger: Path | None = None,
    fixture: Path = FIXTURE,
    golden: Path = GOLDEN,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": "r5-agent-deployment-v1",
        "enabled": True,
        "fixture_directory": str(fixture),
        "fixture_case": "baseline",
        "golden_directory": str(golden),
        "model_mode": model_mode,
        "offline_scenario": "cross_domain",
    }
    for name, value in (
        ("grant", grant),
        ("key_file", key_file),
        ("pricing", pricing),
        ("ledger", ledger),
    ):
        if value is not None:
            if not value.is_absolute():
                raise RunbookError("LIVE_PATH_NOT_ABSOLUTE")
            payload[name] = str(value)
    deployment = R5AgentDeployment.model_validate_json(json.dumps(payload))
    return deployment.model_dump(mode="json")


def load_grant_or_none(path: Path | None) -> U01Grant | None:
    if path is None or not path.is_file():
        return None
    try:
        return load_grant(path)
    except (OSError, ValueError):
        return None


def live_decision(
    *,
    model_mode: str,
    grant: U01Grant | None,
    now: datetime,
    live_execute: bool,
) -> str:
    """ACTIVE 窗口且未显式 --live-execute 时拒绝发请求；其余交给端点判定。"""

    if model_mode != "live" or grant is None:
        return "send"
    if grant.window_status(now) != "ACTIVE":
        return "send"
    return "send" if live_execute else "refused_active_window"


def _admin_kwargs(settings: DatabaseSettings) -> dict[str, Any]:
    return settings.kwargs() | {"autocommit": True}


def create_database(settings: DatabaseSettings) -> DatabaseSettings:
    name = "r5_m04_live_" + uuid4().hex
    with psycopg.connect(**_admin_kwargs(settings)) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return settings.model_copy(update={"name": name})


def drop_database(base: DatabaseSettings, owner: DatabaseSettings) -> None:
    with psycopg.connect(**_admin_kwargs(base)) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(owner.name))
        )


def _write_secret(directory: Path, name: str) -> tuple[Path, bytes]:
    material = secrets.token_bytes(32)
    return _write_private(directory / name, material), material


def _organization(db: psycopg.Connection[dict[str, Any]]) -> tuple[UUID, str, str]:
    organization, app_id, tenant = uuid4(), str(uuid4()), str(uuid4())
    db.execute(
        """INSERT INTO business.organizations
        (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
        (organization, "R5 M04L", app_id, tenant),
    )
    return organization, app_id, tenant


def _principal(
    db: psycopg.Connection[dict[str, Any]],
    organization: UUID,
    app_id: str,
    tenant: str,
    login: str,
    password: str,
) -> tuple[UUID, UUID]:
    principal, identity = uuid4(), uuid4()
    db.execute(
        """INSERT INTO business.principals
        (id,organization_id,display_name,roles) VALUES (%s,%s,%s,%s)""",
        (principal, organization, "R5 M04L operator", ["operator"]),
    )
    db.execute(
        """INSERT INTO business.identities
        (id,organization_id,principal_id,provider,app_id,tenant_key,external_subject)
        VALUES (%s,%s,%s,'web',%s,%s,%s)""",
        (identity, organization, principal, app_id, tenant, login),
    )
    db.execute(
        "INSERT INTO business.web_credentials VALUES (%s,%s,%s,%s,%s,true)",
        (login, organization, principal, identity, password_hash(password)),
    )
    return principal, identity


def _shop(db: psycopg.Connection[dict[str, Any]], organization: UUID) -> UUID:
    shop = uuid4()
    # 与 R5 commerce 夹具同源：shop-a / CNY / Asia/Taipei（端点 fail-closed 复核）。
    db.execute(
        """INSERT INTO business.shops
        (id,organization_id,adapter_kind,external_shop_key,timezone,currency,
         config_ref,environment)
        VALUES (%s,%s,'mock',%s,'Asia/Taipei','CNY','r5_agent_fixture','test')""",
        (shop, organization, SHOP_KEY),
    )
    return shop


def _grant_scope(
    db: psycopg.Connection[dict[str, Any]], organization: UUID, shop: UUID, principal: UUID
) -> None:
    db.execute(
        "INSERT INTO business.principal_shop_scopes VALUES (%s,%s,%s,true)",
        (organization, shop, principal),
    )
    db.execute(
        "INSERT INTO business.principal_role_shop_grants VALUES (%s,%s,%s,'operator',true)",
        (organization, shop, principal),
    )


def prepare_harness(base: DatabaseSettings, runtime_dir: Path, origin: str) -> Harness:
    owner = create_database(base)
    migrate(owner)
    csrf_path, csrf = _write_secret(runtime_dir, "csrf-secret")
    nonce_path, nonce = _write_secret(runtime_dir, "nonce-secret")
    config = WebConfig(
        owner,
        csrf,
        nonce,
        (origin,),
        transport_mode="local_http",
    )
    login = "r5-m04l-" + uuid4().hex[:10]
    password = secrets.token_urlsafe(24)
    with connect(owner) as db:
        organization, app_id, tenant = _organization(db)
        principal, _ = _principal(db, organization, app_id, tenant, login, password)
        shop = _shop(db, organization)
        _grant_scope(db, organization, shop, principal)
    sessions = SessionStore(config)
    bootstrap, _ = sessions.bootstrap(None)
    if bootstrap is None:
        raise RunbookError("SESSION_BOOTSTRAP_FAILED")
    token, data = sessions.login(bootstrap, login, password, "127.0.0.1")
    return Harness(owner, config, token, str(data["csrf_token"]), login)


def write_web_config(runtime_dir: Path, harness: Harness) -> Path:
    database = harness.config.database
    payload = {
        "database": {
            "host": database.host,
            "port": database.port,
            "name": database.name,
            "user": database.user,
            "password_file": str(database.password_file),
        },
        "csrf_secret_file": str(runtime_dir / "csrf-secret"),
        "nonce_secret_file": str(runtime_dir / "nonce-secret"),
        "origins": list(harness.config.origins),
        "transport_mode": "local_http",
    }
    return _write_private(
        runtime_dir / "web-config.json",
        json.dumps(payload, ensure_ascii=True).encode(),
    )


def write_agent_config(runtime_dir: Path, deployment: dict[str, Any]) -> Path:
    return _write_private(
        runtime_dir / "agent-deployment.json",
        json.dumps(deployment, ensure_ascii=True).encode(),
    )


def uvicorn_env(
    *, web_path: Path, agent_path: Path, settings: DatabaseSettings, port: int
) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("COMMERCEOPS_M3_", "COMMERCEOPS_V4_DEMO_"))
        and key
        not in {
            "COMMERCEOPS_P3_CONFIG_FILE",
            "COMMERCEOPS_R5_ACTIONS_ENABLED",
            "COMMERCEOPS_R5_AGENT_CONFIG_FILE",
        }
    }
    env |= {
        "COMMERCEOPS_P3_CONFIG_FILE": str(web_path),
        "COMMERCEOPS_R5_ACTIONS_ENABLED": "true",
        "COMMERCEOPS_R5_AGENT_CONFIG_FILE": str(agent_path),
        "COMMERCEOPS_HOST": "127.0.0.1",
        "COMMERCEOPS_PORT": str(port),
        "COMMERCEOPS_DB_HOST": settings.host,
        "COMMERCEOPS_DB_PORT": str(settings.port),
        "COMMERCEOPS_DB_NAME": settings.name,
        "COMMERCEOPS_DB_USER": settings.user,
        "COMMERCEOPS_DB_PASSWORD_FILE": str(settings.password_file),
    }
    return env


@contextmanager
def owned_pg(runtime_dir: Path) -> Iterator[DatabaseSettings]:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    pass_file = runtime_dir / "pg-pass"
    if not pass_file.exists():
        _write_private(pass_file, secrets.token_urlsafe(24).encode())
    exists = (
        subprocess.run(
            ["docker", "inspect", PG_CONTAINER],
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )
    if not exists:
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                PG_CONTAINER,
                "-e",
                "POSTGRES_PASSWORD_FILE=/run/secrets/pg-pass",
                "-e",
                "POSTGRES_DB=postgres",
                "-p",
                f"127.0.0.1:{PG_PORT}:5432",
                "-v",
                f"{PG_VOLUME}:/var/lib/postgresql/data",
                "-v",
                f"{pass_file}:/run/secrets/pg-pass:ro",
                PG_IMAGE,
            ],
            check=True,
            capture_output=True,
        )
    else:
        subprocess.run(["docker", "start", PG_CONTAINER], check=True, capture_output=True)
    settings = DatabaseSettings(
        host="127.0.0.1",
        port=PG_PORT,
        name="postgres",
        user="postgres",
        password_file=pass_file,
    )
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        ready = subprocess.run(
            ["docker", "exec", PG_CONTAINER, "pg_isready", "-U", "postgres", "-d", "postgres"],
            check=False,
            capture_output=True,
        )
        if ready.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RunbookError("PG_NOT_READY")
    yield settings


def stop_owned_pg() -> None:
    subprocess.run(["docker", "stop", PG_CONTAINER], check=False, capture_output=True)


def start_uvicorn(env: dict[str, str], port: int) -> subprocess.Popen[bytes]:
    process = subprocess.Popen(
        [sys.executable, "-m", "commerceops.entrypoints.api"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 45
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=2.0) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RunbookError("UVICORN_EXITED")
            try:
                response = client.get("/health/live")
                if response.status_code == 200:
                    return process
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
    process.terminate()
    raise RunbookError("UVICORN_NOT_READY")


def stop_uvicorn(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def call_turns(
    *,
    port: int,
    token: str,
    csrf: str,
    origin: str,
    timeout: float = 90.0,
) -> httpx.Response:
    body = {
        "shop_key": SHOP_KEY,
        "question": QUESTION,
        "period_from": PERIOD_FROM,
        "period_to": PERIOD_TO,
    }
    headers = {"Origin": origin, "X-CSRF-Token": csrf}
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        timeout=timeout,
        cookies={SESSION_COOKIE: token},
    ) as client:
        return client.post(TURNS_PATH, json=body, headers=headers)


def agent_assertions(body: dict[str, Any]) -> dict[str, bool]:
    raw_traces = body.get("traces")
    traces: list[Any] = raw_traces if isinstance(raw_traces, list) else []
    raw_claims = body.get("claims")
    claims: list[Any] = raw_claims if isinstance(raw_claims, list) else []
    domains = {
        trace.get("domain")
        for trace in traces
        if isinstance(trace, dict) and isinstance(trace.get("domain"), str)
    }
    refs = {ref for claim in claims if isinstance(claim, dict) for ref in claim.get("refs", [])}
    return {
        "complete": body.get("status") == "complete",
        "two_tools": len(traces) >= 2,
        "two_domains": len(domains) >= 2,
        "claims_with_refs": bool(claims) and all(claim.get("refs") for claim in claims),
        "claims_refs_match": refs == set(body.get("evidence_refs", [])),
        "evidence_mode_offline": body.get("evidence_mode") == "offline_stub",
    }


def ledger_calls(path: Path | None) -> int | None:
    """只读台账条目数；文件缺失/不可解析返回 None（不猜测）。"""

    if path is None:
        return None
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    calls = raw.get("calls")
    return len(calls) if isinstance(calls, list) else None


def provider_evidence(
    *,
    mode: str,
    decision: str,
    window_status: str | None,
    http_status: int,
    body: dict[str, Any],
    ledger_before: int | None,
    ledger_after: int | None,
) -> dict[str, Any]:
    """按实际路径产出 provider 字段；无法精确获取写 null 并标注 not_captured。

    - offline_stub / 未发请求 / 窗口非 ACTIVE：0/false（端点不会构造模型适配器）。
    - live 且窗口 ACTIVE（仅 --live-execute 会发送）：
      * 200 且 actual_provider：请求数以台账新增条目为准；与 model_calls 不一致或
        台账不可读时按 complete 回退 response.model_calls，否则 null+not_captured；
        key_read=true（构造适配器时已读取 key 文件）。
      * MODEL_NOT_ENABLED：适配器未构造，请求数=台账新增（不可读则 0）；
        key_read=null（构造失败可能在读 key 之后，无法分辨）。
      * 其他 5xx：请求数取台账新增（不可读则 null）；key_read=null。
    """

    delta = (
        ledger_after - ledger_before
        if ledger_before is not None and ledger_after is not None
        else None
    )
    if delta is not None and delta < 0:
        delta = None
    if mode == "offline_stub":
        return {
            "actual_provider_requests": 0,
            "actual_provider_requests_source": "offline_stub",
            "key_read": False,
            "read_flag_source": "offline_stub",
            "not_captured": [],
        }
    if decision == "refused_active_window":
        return {
            "actual_provider_requests": 0,
            "actual_provider_requests_source": "no_request_sent",
            "key_read": False,
            "read_flag_source": "no_request_sent",
            "not_captured": [],
        }
    if window_status != "ACTIVE":
        return {
            "actual_provider_requests": 0,
            "actual_provider_requests_source": "window_not_active",
            "key_read": False,
            "read_flag_source": "window_not_active",
            "not_captured": [],
        }
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    error_code = error.get("code") if isinstance(error, dict) else None
    model_calls = body.get("model_calls")
    if http_status == 200 and body.get("evidence_mode") == "actual_provider":
        requests = delta
        source = "ledger_calls_delta"
        not_captured: list[str] = []
        if delta is not None and isinstance(model_calls, int) and delta != model_calls:
            requests, source = None, "ledger_vs_model_calls_mismatch"
        elif requests is None and body.get("status") == "complete" and isinstance(model_calls, int):
            requests, source = model_calls, "response.model_calls"
        if requests is None:
            not_captured.append("actual_provider_requests")
        return {
            "actual_provider_requests": requests,
            "actual_provider_requests_source": source,
            "key_read": True,
            "read_flag_source": "actual_provider_adapter",
            "not_captured": not_captured,
        }
    if error_code == "MODEL_NOT_ENABLED":
        return {
            "actual_provider_requests": delta if delta is not None else 0,
            "actual_provider_requests_source": "ledger_calls_delta"
            if delta is not None
            else "model_not_enabled_path",
            "key_read": None,
            "read_flag_source": "adapter_construction_unknown",
            "not_captured": ["key_read"],
        }
    return {
        "actual_provider_requests": delta,
        "actual_provider_requests_source": "ledger_calls_delta"
        if delta is not None
        else "not_captured",
        "key_read": None,
        "read_flag_source": "not_captured",
        "not_captured": ["actual_provider_requests", "key_read"] if delta is None else ["key_read"],
    }


def evidence_payload(
    *,
    mode: str,
    decision: str,
    http_status: int,
    body: dict[str, Any],
    request_body: dict[str, Any],
    window_status: str | None,
    provider: dict[str, Any],
    started_at: str,
    finished_at: str,
) -> dict[str, Any]:
    agent = {
        key: body.get(key)
        for key in (
            "status",
            "run_id",
            "model_calls",
            "tool_calls",
            "scanned_rows",
            "evidence_mode",
            "traces",
            "claims",
            "evidence_refs",
            "budget",
            "stop_reason",
            "observer_error",
        )
    }
    error = body.get("error") if isinstance(body.get("error"), dict) else None
    evidence: dict[str, Any] = {
        "schema_version": EVIDENCE_SCHEMA,
        "mode": mode,
        "decision": decision,
        "started_at": started_at,
        "finished_at": finished_at,
        "git_head": _git("rev-parse", "HEAD"),
        "git_tree": _git("rev-parse", "HEAD^{tree}"),
        "request": {
            "shop_key": request_body["shop_key"],
            "period_from": request_body["period_from"],
            "period_to": request_body["period_to"],
            "question_sha256": hashlib.sha256(request_body["question"].encode()).hexdigest(),
            "session_cookie_present": True,
            "csrf_header_present": True,
        },
        "http": {"status": http_status},
        "window_status": window_status,
        "agent": agent,
        "error": error,
        "assertions": agent_assertions(body) if http_status == 200 else {},
        "provider": provider,
    }
    return evidence


def _git(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN"


def _resolve_path(value: str | None, *, must_exist: bool) -> Path | None:
    if value is None:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute() or (must_exist and not path.exists()):
        raise RunbookError("LIVE_PATH_INVALID")
    return path


def run(args: argparse.Namespace) -> int:
    runtime_dir = Path(args.runtime_dir).expanduser()
    evidence_dir = Path(args.evidence_dir).expanduser()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    port = args.port
    origin = f"http://127.0.0.1:{port}"
    started_at = datetime.now(UTC).isoformat()
    grant = _resolve_path(args.grant, must_exist=True)
    key_file = _resolve_path(args.key_file, must_exist=False)
    pricing = _resolve_path(args.pricing, must_exist=False)
    ledger = _resolve_path(args.ledger, must_exist=False)
    deployment = build_agent_deployment(
        model_mode=args.mode,
        grant=grant,
        key_file=key_file,
        pricing=pricing,
        ledger=ledger,
    )
    owner: DatabaseSettings | None = None
    base: DatabaseSettings | None = None
    process: subprocess.Popen[bytes] | None = None
    owned = False
    try:
        with _pg(args, runtime_dir) as (settings, owned_flag):
            base, owned = settings, owned_flag
            harness = prepare_harness(base, runtime_dir, origin)
            owner = harness.owner
            web_path = write_web_config(runtime_dir, harness)
            agent_path = write_agent_config(runtime_dir, deployment)
            env = uvicorn_env(web_path=web_path, agent_path=agent_path, settings=owner, port=port)
            process = start_uvicorn(env, port)
            grant_value = load_grant_or_none(grant) if args.mode == "live" else None
            window_status = (
                None if grant_value is None else grant_value.window_status(datetime.now(UTC))
            )
            decision = live_decision(
                model_mode=args.mode,
                grant=grant_value,
                now=datetime.now(UTC),
                live_execute=args.live_execute,
            )
            ledger_before: int | None = None
            ledger_after: int | None = None
            if decision == "refused_active_window":
                body: dict[str, Any] = {}
                status = 0
            else:
                if args.mode == "live":
                    ledger_before = ledger_calls(ledger)
                response = call_turns(
                    port=port,
                    token=harness.token,
                    csrf=harness.csrf,
                    origin=origin,
                )
                status = response.status_code
                body = response.json()
                if args.mode == "live":
                    ledger_after = ledger_calls(ledger)
            provider = provider_evidence(
                mode=args.mode,
                decision=decision,
                window_status=window_status,
                http_status=status,
                body=body,
                ledger_before=ledger_before,
                ledger_after=ledger_after,
            )
            finished_at = datetime.now(UTC).isoformat()
            evidence = evidence_payload(
                mode=args.mode,
                decision=decision,
                http_status=status,
                body=body,
                request_body={
                    "shop_key": SHOP_KEY,
                    "question": QUESTION,
                    "period_from": PERIOD_FROM,
                    "period_to": PERIOD_TO,
                },
                window_status=window_status,
                provider=provider,
                started_at=started_at,
                finished_at=finished_at,
            )
            path = evidence_dir / f"m04l-{utc_stamp()}-{args.mode}.json"
            _write_private(path, json.dumps(evidence, ensure_ascii=False, indent=2).encode())
            print(
                json.dumps(
                    {
                        "evidence": str(path),
                        "decision": decision,
                        "http_status": status,
                        "assertions": evidence["assertions"],
                        "error": evidence["error"],
                    },
                    ensure_ascii=False,
                )
            )
            if decision == "refused_active_window":
                return 0
            if args.mode == "offline_stub":
                return 0 if all(evidence["assertions"].values()) else 1
            if status == 200:
                return 0 if evidence["assertions"].get("complete") else 1
            return 0 if (evidence["error"] or {}).get("code") == "MODEL_NOT_ENABLED" else 1
    finally:
        if process is not None:
            stop_uvicorn(process)
        if owner is not None and base is not None and not args.keep_db:
            try:
                drop_database(base, owner)
            except psycopg.Error:
                pass
        if owned and not args.keep_pg:
            stop_owned_pg()


@contextmanager
def _pg(args: argparse.Namespace, runtime_dir: Path) -> Iterator[tuple[DatabaseSettings, bool]]:
    if args.start_pg:
        with owned_pg(runtime_dir) as settings:
            yield settings, True
        return
    settings = DatabaseSettings()
    with connect(settings) as db:
        db.execute("SELECT 1")
    yield settings, False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M-04L 端点运行器（默认 offline_stub）")
    parser.add_argument("--mode", choices=("offline_stub", "live"), default="offline_stub")
    parser.add_argument("--port", type=int, default=34211)
    parser.add_argument("--runtime-dir", default=str(RUNTIME))
    parser.add_argument("--evidence-dir", default=str(EVIDENCE))
    parser.add_argument("--start-pg", action="store_true", help="启动/复用自有测试 PG 容器")
    parser.add_argument("--keep-db", action="store_true")
    parser.add_argument("--keep-pg", action="store_true", help="结束后不停止自有 PG 容器")
    parser.add_argument("--live-execute", action="store_true", help="ACTIVE 窗口下允许发请求")
    parser.add_argument("--grant")
    parser.add_argument("--key-file")
    parser.add_argument("--pricing")
    parser.add_argument("--ledger")
    args = parser.parse_args(argv)
    if (
        args.mode == "live"
        and args.live_execute
        and not all((args.grant, args.key_file, args.pricing, args.ledger))
    ):
        parser.error("--live-execute 需要完整 grant/key/pricing/ledger")
    try:
        return run(args)
    except RunbookError as error:
        print(json.dumps({"status": "ERROR", "reason": str(error)}), file=sys.stderr)
        return 2
    except (OSError, ValueError, psycopg.Error):
        print(json.dumps({"status": "ERROR", "reason": "RUNBOOK_FAILED"}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
