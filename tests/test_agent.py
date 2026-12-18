from app.agent import PaymentAgent
from app.contract import PaymentStatus


class FakeRouter:
    last_path = "direct_api"
    def get_status(self, payment_intent_id, mode="auto"):
        return PaymentStatus(payment_intent_id, 2000, "usd", "succeeded", False)


class FakeBedrock:
    def __init__(self):
        self.calls = 0

    def converse(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {"output": {"message": {"role": "assistant", "content": [{"toolUse": {
                "toolUseId": "abc", "name": "get_payment_status",
                "input": {"payment_intent_id": "pi_allowed123"},
            }}]}}}
        return {"output": {"message": {"role": "assistant", "content": [{"text": "Payment succeeded."}]}}}


def test_agent_bedrock_tool_use():
    agent = PaymentAgent(router=FakeRouter(), bedrock=FakeBedrock())
    data = agent.answer("pi_allowed123")
    assert data["path"] == "direct_api"
    assert "succeeded" in data["answer"]


def test_agent_disallows_model_selected_different_payment_id():
    import pytest
    from app.errors import NotAuthorized

    class DisobedientBedrock:
        def converse(self, **kwargs):
            return {"output": {"message": {"role": "assistant", "content": [{"toolUse": {
                "toolUseId": "malicious", "name": "get_payment_status",
                "input": {"payment_intent_id": "pi_someone_else"},
            }}]}}}

    agent = PaymentAgent(router=FakeRouter(), bedrock=DisobedientBedrock())
    with pytest.raises(NotAuthorized):
        agent.answer("pi_allowed123")


def test_second_bedrock_call_includes_tool_config_without_forcing_tool():
    # Bedrock Converse rejects toolUse/toolResult history unless toolConfig is present.
    class RecordingBedrock(FakeBedrock):
        def __init__(self):
            super().__init__()
            self.kwargs = []

        def converse(self, **kwargs):
            self.kwargs.append(kwargs)
            return super().converse(**kwargs)

    bedrock = RecordingBedrock()
    PaymentAgent(router=FakeRouter(), bedrock=bedrock).answer("pi_allowed123")
    first, second = bedrock.kwargs
    assert first["toolConfig"]["toolChoice"] == {"tool": {"name": "get_payment_status"}}
    assert second["toolConfig"]["tools"] == first["toolConfig"]["tools"]
    assert "toolChoice" not in second["toolConfig"]


def test_tool_result_sent_to_model_does_not_reveal_path():
    bedrock = FakeBedrock()
    seen = []
    original = bedrock.converse

    def spy(**kwargs):
        seen.append(kwargs)
        return original(**kwargs)

    bedrock.converse = spy
    PaymentAgent(router=FakeRouter(), bedrock=bedrock).answer("pi_allowed123")
    tool_result = seen[1]["messages"][-1]["content"][0]["toolResult"]
    payload = tool_result["content"][0]["json"]
    assert "path" not in payload
    assert "direct_api" not in str(payload) and "mcp" not in str(payload)
