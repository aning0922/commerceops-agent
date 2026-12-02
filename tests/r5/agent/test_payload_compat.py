"""A3-G3：ResultPayload 加法字段可缺省、M3 载荷逐字节不变；AgentResult 启用扩展。"""

import json
from typing import get_args

import pytest
from commerceops.application.commerce.readonly_inquiry_executor import Outcome
from commerceops.application.commerce.readonly_inquiry_service_contracts import ResultPayload
from commerceops.application.r5.agent.contracts import AgentResult, AgentStatus
from commerceops.application.r5.agent.stub import OfflineStubChooser

from tests.r5.agent import support

pytestmark = pytest.mark.offline
BASE_FIELDS = {
    "schema_version",
    "status",
    "model_calls",
    "tool_calls",
    "scanned_rows",
    "traces",
    "results",
    "evidence_refs",
    "claims",
    "clarification_options",
    "evidence_mode",
    "workflow_version",
}
EXTENDED_FIELDS = {"run_id", "turn_id", "provenance_summary", "budget"}


def test_result_payload_extension_is_defaulted_and_invisible() -> None:
    payload = ResultPayload.from_outcome(Outcome("access_denied", 0, 0, 0, ()))

    assert payload.run_id is None
    assert payload.turn_id == 1
    assert payload.provenance_summary == ()
    assert payload.budget is None
    dumped = json.loads(payload.model_dump_json())
    assert set(dumped) == BASE_FIELDS
    schema = ResultPayload.model_json_schema()
    assert set(schema["properties"]) == BASE_FIELDS
    assert not EXTENDED_FIELDS & set(schema.get("$defs", {}))


def test_m3_failure_payload_round_trip_unchanged() -> None:
    known = ResultPayload.from_outcome(Outcome("access_denied", 1, 0, 3, ()))
    failed = ResultPayload.safe_failure(known)

    assert failed.run_id is None and failed.budget is None
    assert failed.model_dump_json() == (
        '{"schema_version":"p6-inquiry-result-v1","status":"access_denied",'
        '"model_calls":1,"tool_calls":0,"scanned_rows":3,"traces":[],"results":[],'
        '"evidence_refs":[],"claims":[],"clarification_options":[],'
        '"evidence_mode":"offline_stub","workflow_version":"p6-readonly-inquiry-v1"}'
    )
    assert (
        failed.model_dump_json()
        == ResultPayload.model_validate_json(failed.model_dump_json()).model_dump_json()
    )
    assert set(json.loads(failed.model_dump_json())) == BASE_FIELDS


def test_agent_status_vocabulary_matches_m3() -> None:
    m3_status = get_args(ResultPayload.model_fields["status"].annotation)
    assert set(get_args(AgentStatus)) == set(m3_status)


def test_agent_result_activates_extended_fields() -> None:
    result = support.result(support.run(OfflineStubChooser("cross_domain")))
    dumped = json.loads(result.model_dump_json())

    assert set(dumped) == BASE_FIELDS | EXTENDED_FIELDS | {
        "profit_results",
        "stop_reason",
        "observer_error",
    }
    assert dumped["run_id"] == str(support.RUN_ID)
    assert dumped["turn_id"] == 1
    assert dumped["workflow_version"] == "r5-agent-v1"
    assert dumped["budget"]["model_calls_limit"] == 3
    schema = AgentResult.model_json_schema()
    assert EXTENDED_FIELDS <= set(schema["properties"])


def test_agent_result_refuses_m3_outcome_conversion() -> None:
    result = support.result(support.run(OfflineStubChooser("cross_domain")))
    with pytest.raises(TypeError, match="AGENT_RESULT_NOT_INQUIRY_OUTCOME"):
        result.outcome()
    with pytest.raises(TypeError, match="AGENT_RESULT_REQUIRES_AGENT_OUTCOME"):
        AgentResult.from_outcome(Outcome("access_denied", 0, 0, 0, ()))
    with pytest.raises(TypeError, match="AGENT_RESULT_NOT_INQUIRY_OUTCOME"):
        AgentResult.safe_failure(None)
