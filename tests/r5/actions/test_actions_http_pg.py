"""A4 HTTP：/api/v5 草稿与确认端点复用会话/CSRF/Origin，并保持原键回执。"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.r5.actions import support

pytestmark = pytest.mark.integration


def _headers(user: support.User) -> dict[str, str]:
    return {"Origin": support.ORIGIN, "X-CSRF-Token": user.csrf}


def _client(owned: support.Owned) -> TestClient:
    client = owned.client()
    client.cookies.set(support.SESSION, owned.users["creator"].token)
    return client


def test_http_draft_confirm_and_replay() -> None:
    with support.owned_database() as owned:
        client = _client(owned)
        user = owned.users["creator"]
        create = client.post(
            "/api/v5/r5/actions/drafts",
            json=owned.draft().model_dump(mode="json"),
            headers=_headers(user),
        )
        assert create.status_code == 200, create.text
        draft = create.json()["draft"]
        assert draft["status"] == "draft"
        request_key = str(uuid4())
        body = {
            "schema_version": "r5-action-draft-v1",
            "draft_id": draft["draft_id"],
            "request_key": request_key,
            "expected_facts_hash": draft["facts_hash"],
            "expected_version": 1,
            "decision": "confirm",
            "reason": None,
        }
        confirm = client.post(
            f"/api/v5/r5/actions/drafts/{draft['draft_id']}/confirm",
            json=body,
            headers=_headers(user),
        )
        assert confirm.status_code == 200, confirm.text
        receipt = confirm.json()["receipt"]
        assert receipt["task_id"] and receipt["item_id"]
        assert receipt["duplicate"] is False
        replay = client.post(
            f"/api/v5/r5/actions/drafts/{draft['draft_id']}/confirm",
            json=body,
            headers=_headers(user),
        )
        assert replay.status_code == 200
        assert replay.json()["receipt"]["duplicate"] is True
        assert replay.json()["receipt"]["item_id"] == receipt["item_id"]
        read = client.get(
            f"/api/v5/r5/actions/drafts/{draft['draft_id']}",
            headers={"Origin": support.ORIGIN},
        )
        assert read.status_code == 200 and read.json()["draft"]["status"] == "confirmed"
        lookup = client.get(
            f"/api/v5/r5/actions/confirmations/{request_key}",
            headers={"Origin": support.ORIGIN},
        )
        assert lookup.status_code == 200
        assert lookup.json()["status"] == "CONFIRMED"
        unknown = client.get(
            f"/api/v5/r5/actions/confirmations/{uuid4()}",
            headers={"Origin": support.ORIGIN},
        )
        assert unknown.status_code == 200 and unknown.json()["status"] == "UNKNOWN"


def test_http_confirm_requires_csrf_and_matching_path() -> None:
    with support.owned_database() as owned:
        client = _client(owned)
        user = owned.users["creator"]
        create = client.post(
            "/api/v5/r5/actions/drafts",
            json=owned.draft().model_dump(mode="json"),
            headers=_headers(user),
        )
        draft = create.json()["draft"]
        body = {
            "schema_version": "r5-action-draft-v1",
            "draft_id": draft["draft_id"],
            "request_key": str(uuid4()),
            "expected_facts_hash": draft["facts_hash"],
            "expected_version": 1,
            "decision": "confirm",
        }
        missing = client.post(
            f"/api/v5/r5/actions/drafts/{draft['draft_id']}/confirm",
            json=body,
            headers={"Origin": support.ORIGIN},
        )
        assert missing.status_code == 403
        assert missing.json()["error"]["code"] == "CSRF_INVALID"
        mismatch = client.post(
            f"/api/v5/r5/actions/drafts/{uuid4()}/confirm",
            json=body,
            headers=_headers(user),
        )
        assert mismatch.status_code == 422
        assert mismatch.json()["error"]["code"] == "INVALID_REQUEST"
