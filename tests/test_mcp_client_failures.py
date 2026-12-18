"""Failure injection at the real MCP adapter: which MCP failures fall back, and which never do."""
import json

import httpx
import pytest

from app.contract import PaymentStatus
from app.errors import ConfigurationError, InvalidPaymentId, NotAuthorized
from app.mcp_client import McpAdapter
from app.mcp_protocol import handle_mcp
from app.resilience import PaymentRouter

GOOD = {"payment_intent_id": "pi_allowed123", "amount": 2000, "currency": "usd",
        "status": "succeeded", "livemode": False}


class FakeDirect:
    def __init__(self):
        self.calls = 0

    def get_status(self, payment_intent_id):
        self.calls += 1
        return PaymentStatus(payment_intent_id, 2000, "usd", "succeeded", False)


class FakeStripe:
    def get_status(self, payment_intent_id):
        return PaymentStatus(payment_intent_id, 2000, "usd", "succeeded", False)


def tool_result(structured, is_error=False):
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 3, "result": {
        "isError": is_error, "structuredContent": structured}})


def make_router(tools_call):
    """Real McpAdapter over a mock transport: discovery works, tools/call is injected."""
    def handler(req):
        message = json.loads(req.content)
        if message.get("method") == "tools/call":
            return tools_call(req)
        status, obj = handle_mcp(message, adapter=FakeStripe())
        return httpx.Response(status, json=obj) if obj else httpx.Response(status)

    adapter = McpAdapter(url="http://127.0.0.1:8765/mcp",
                         client=httpx.Client(transport=httpx.MockTransport(handler)))
    direct = FakeDirect()
    return PaymentRouter(mcp=adapter, direct=direct), direct


def raise_timeout(req):
    raise httpx.ConnectTimeout("timed out", request=req)


def raise_connect_error(req):
    raise httpx.ConnectError("refused", request=req)


FALLBACK_CASES = {
    "http_500": lambda req: httpx.Response(500),
    "http_501": lambda req: httpx.Response(501),
    "http_502": lambda req: httpx.Response(502),
    "http_503": lambda req: httpx.Response(503),
    "http_504": lambda req: httpx.Response(504),
    "http_505": lambda req: httpx.Response(505),
    "timeout": raise_timeout,
    "connection_refused": raise_connect_error,
    "non_json_body": lambda req: httpx.Response(200, content=b"<html>gateway</html>"),
    "json_array_body": lambda req: httpx.Response(200, json=[1, 2]),
    "result_not_object": lambda req: httpx.Response(200, json={"jsonrpc": "2.0", "id": 3, "result": "x"}),
    "missing_structured_content": lambda req: httpx.Response(
        200, json={"jsonrpc": "2.0", "id": 3, "result": {"isError": False}}),
    "structured_content_missing_fields": lambda req: tool_result({"payment_intent_id": "pi_allowed123"}),
    "structured_content_bad_amount": lambda req: tool_result({**GOOD, "amount": "abc"}),
    "wrong_payment_intent_returned": lambda req: tool_result({**GOOD, "payment_intent_id": "pi_other999"}),
}


@pytest.mark.parametrize("case", sorted(FALLBACK_CASES))
def test_mcp_outage_or_malformed_response_falls_back(case):
    router, direct = make_router(FALLBACK_CASES[case])
    item = router.get_status("pi_allowed123")
    assert item.status == "succeeded"
    assert router.last_path == "direct_api"
    assert direct.calls == 1


NO_FALLBACK_CASES = {
    "http_401": (lambda req: httpx.Response(401), NotAuthorized),
    "http_403": (lambda req: httpx.Response(403), NotAuthorized),
    "tool_not_authorized": (lambda req: tool_result(
        {"error_code": "NOT_AUTHORIZED", "message": "no"}, is_error=True), NotAuthorized),
    "tool_invalid_id": (lambda req: tool_result(
        {"error_code": "INVALID_PAYMENT_ID", "message": "bad"}, is_error=True), InvalidPaymentId),
    "livemode_true": (lambda req: tool_result({**GOOD, "livemode": True}), NotAuthorized),
    "json_rpc_error": (lambda req: httpx.Response(200, json={
        "jsonrpc": "2.0", "id": 3, "error": {"code": -32602, "message": "bad params"}}), ConfigurationError),
    "http_400": (lambda req: httpx.Response(400), ConfigurationError),
}


@pytest.mark.parametrize("case", sorted(NO_FALLBACK_CASES))
def test_security_and_client_errors_never_fall_back(case):
    tools_call, expected = NO_FALLBACK_CASES[case]
    router, direct = make_router(tools_call)
    with pytest.raises(expected):
        router.get_status("pi_allowed123")
    assert direct.calls == 0


def test_invalid_payment_id_rejected_before_any_path():
    router, direct = make_router(lambda req: pytest.fail("MCP must not be called"))
    with pytest.raises(InvalidPaymentId):
        router.get_status("not-a-payment-id")
    assert direct.calls == 0


def test_unallowlisted_payment_id_rejected_before_any_path():
    router, direct = make_router(lambda req: pytest.fail("MCP must not be called"))
    with pytest.raises(NotAuthorized):
        router.get_status("pi_someoneelse1")
    assert direct.calls == 0
