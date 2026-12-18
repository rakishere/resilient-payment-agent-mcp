"""With FALLBACK_ENABLED=false, the /chat Lambda returns an error instead of a fallback answer."""
import json

from app import agent_lambda
from app.agent import PaymentAgent
from app.contract import PaymentStatus
from app.errors import McpUnavailable
from app.resilience import PaymentRouter

PAYMENT = PaymentStatus("pi_allowed123", 2000, "usd", "succeeded", False)


class Adapter:
    def __init__(self, exception=None):
        self.exception = exception
        self.calls = 0

    def get_status(self, _id):
        self.calls += 1
        if self.exception:
            raise self.exception
        return PAYMENT


def _chat(monkeypatch, router):
    monkeypatch.setattr(agent_lambda, "AGENT", PaymentAgent(router=router))
    event = {"httpMethod": "POST", "body": json.dumps({"payment_intent_id": "pi_allowed123", "use_ai": False})}
    response = agent_lambda.lambda_handler(event, None)
    return response["statusCode"], json.loads(response["body"])


def test_fail_loud_returns_503_mcp_unavailable(monkeypatch):
    direct = Adapter()
    router = PaymentRouter(mcp=Adapter(McpUnavailable("down")), direct=direct, fallback_enabled=False)
    status, body = _chat(monkeypatch, router)
    assert status == 503
    assert body["error"] == "MCP_UNAVAILABLE"
    assert direct.calls == 0


def test_fallback_on_returns_200_from_direct_api(monkeypatch):
    router = PaymentRouter(mcp=Adapter(McpUnavailable("down")), direct=Adapter(), fallback_enabled=True)
    status, body = _chat(monkeypatch, router)
    assert status == 200
    assert body["path"] == "direct_api"
