"""Structured workflow generation using the same model policy and adapter as production."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from packages.contracts.runtime import RuntimeModel
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflows import WorkflowNodeSpec

CTX = TenantContext("tenant", "user", TenantRole.MEMBER)
SPEC = WorkflowNodeSpec(id="analysis", type="llm", title="评估", response_format="json_schema",
                        output_schema={"count": {"type": "number"}, "note": {"type": "string", "required": False}})


def run(client, spec=SPEC, allowed=None):
    from packages.platform_core.adapters.models.completion import complete
    from packages.platform_core.application.workflow_model import WorkflowModel

    factory = Mock()
    factory.build_model.return_value = RuntimeModel(client, model_id="model")
    factory.list_models.return_value = [Mock(model_id="model")]
    return WorkflowModel(factory, complete)(
        CTX, spec, project_id="project", allowed=allowed, session_id="thread", user_prompt="分析", system_prompt="规则",
    )


@pytest.mark.parametrize("invalid", ['{"count":true}', '{"count":NaN}', '{"count":1e400}', '{"count":"2"}', '[]'])
def test_repairs_invalid_json_once_and_adds_usage(invalid):
    client = Mock(spec=["invoke"])
    client.invoke.side_effect = [
        SimpleNamespace(content=invalid, usage_metadata={"input_tokens": 2, "output_tokens": 3}),
        SimpleNamespace(content=[{"type": "text", "text": '```json\n{"count": 4}\n```'}],
                        response_metadata={"usage": {"prompt_tokens": 4, "completion_tokens": 5, "cached_tokens": 1}}),
    ]
    result = run(client)
    assert json.loads(result.text) == result.data == {"count": 4}
    assert result.usage == {"input_tokens": 6, "output_tokens": 8, "total_tokens": 14, "cached_tokens": 1}
    assert result.model == "model"
    assert len(client.invoke.call_args.args[0]) == 3


def test_workflow_invalid_repair_stops_and_whitelist_precedes_invoke():
    client = Mock(spec=["invoke"])
    client.invoke.return_value = SimpleNamespace(content="bad json")
    with pytest.raises(AuthorizationError):
        run(client, allowed=("different",))
    client.invoke.assert_not_called()
    with pytest.raises(ValueError, match="analysis"):
        run(client)
    assert client.invoke.call_count == 2


def test_untrusted_model_response_cannot_supply_runtime_metadata():
    client = Mock(spec=["invoke"])
    client.invoke.return_value = SimpleNamespace(content='{"count":2,"_usage":{"total_tokens":99999},"_metrics":{}}')
    result = run(client)
    assert result.data == {"count": 2}
    assert not result.usage
