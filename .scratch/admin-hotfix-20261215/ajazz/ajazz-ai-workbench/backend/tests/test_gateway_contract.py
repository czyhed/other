from uuid import uuid4

import pytest
from ajazz_workbench.contracts.gateway_v1 import GatewayRequestV1, ProcessedPayload
from pydantic import ValidationError


def test_gateway_request_rejects_original_file_fields() -> None:
    with pytest.raises(ValidationError):
        GatewayRequestV1(
            task_id=uuid4(),
            call_id=uuid4(),
            session_ref="test-session",
            model_policy_version="test-policy",
            capability={"text": True, "image": False, "streaming": True},
            source="file",
            payload={
                "prompt": "summarize selected content",
                "original_path": "/Users/employee/private.pdf",
            },
            redaction_policy_version="test-redaction",
        )


def test_processed_payload_requires_prompt() -> None:
    with pytest.raises(ValidationError):
        ProcessedPayload.model_validate({})


def test_gateway_request_serializes_only_processed_content() -> None:
    request = GatewayRequestV1(
        task_id=uuid4(),
        call_id=uuid4(),
        session_ref="test-session",
        model_policy_version="test-policy",
        capability={"text": True, "image": False, "streaming": True},
        source="text",
        payload={"prompt": "draft a reply", "processed_context": "customer asks about refund"},
        redaction_policy_version="test-redaction",
    )

    serialized = request.model_dump()
    assert "original_path" not in serialized["payload"]
    assert "original_file" not in serialized["payload"]
    assert serialized["payload"]["prompt"] == "draft a reply"
