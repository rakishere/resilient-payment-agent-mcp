import pytest

from app.contract import PaymentStatus
from app.errors import McpUnavailable, NotAuthorized, ProviderUnavailable
from app.resilience import CircuitBreaker, PaymentRouter

PAYMENT = PaymentStatus("pi_allowed123", 2000, "usd", "requires_payment_method", False)


class FakeAdapter:
    def __init__(self, result=None, exception=None):
        self.result = result or PAYMENT
        self.exception = exception
        self.calls = 0

    def get_status(self, _id):
        self.calls += 1
        if self.exception:
            raise self.exception
        return self.result


def test_primary_when_healthy():
    mcp, direct = FakeAdapter(), FakeAdapter()
    router = PaymentRouter(mcp=mcp, direct=direct)
    assert router.get_status("pi_allowed123") == PAYMENT
    assert router.last_path == "mcp"
    assert (mcp.calls, direct.calls) == (1, 0)


def test_outage_falls_back_and_opens_breaker():
    mcp, direct = FakeAdapter(exception=McpUnavailable("server offline")), FakeAdapter()
    clock = [100]
    breaker = CircuitBreaker(threshold=2, reset_seconds=15, clock=lambda: clock[0])
    router = PaymentRouter(mcp=mcp, direct=direct, breaker=breaker)
    router.get_status("pi_allowed123")
    router.get_status("pi_allowed123")
    router.get_status("pi_allowed123")
    assert (mcp.calls, direct.calls) == (2, 3)
    clock[0] += 16
    mcp.exception = None
    router.get_status("pi_allowed123")
    assert router.last_path == "mcp"
    assert breaker.failures == 0


def test_auth_errors_never_fallback():
    mcp, direct = FakeAdapter(exception=NotAuthorized("no")), FakeAdapter()
    with pytest.raises(NotAuthorized):
        PaymentRouter(mcp=mcp, direct=direct).get_status("pi_allowed123")
    assert direct.calls == 0


def test_stripe_outage_never_fallback():
    mcp, direct = FakeAdapter(exception=ProviderUnavailable("Stripe down")), FakeAdapter()
    with pytest.raises(ProviderUnavailable):
        PaymentRouter(mcp=mcp, direct=direct).get_status("pi_allowed123")
    assert direct.calls == 0


# FALLBACK_ENABLED switch (fail loud when false)

@pytest.mark.parametrize("value", [None, "true", "TRUE", "1", "yes", ""])
def test_fallback_enabled_by_default_and_for_truthy_values(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("FALLBACK_ENABLED", raising=False)
    else:
        monkeypatch.setenv("FALLBACK_ENABLED", value)
    assert PaymentRouter(mcp=FakeAdapter(), direct=FakeAdapter()).fallback_enabled is True


@pytest.mark.parametrize("value", ["false", "False", " FALSE ", "0", "no", "off"])
def test_fallback_disabled_values(monkeypatch, value):
    monkeypatch.setenv("FALLBACK_ENABLED", value)
    assert PaymentRouter(mcp=FakeAdapter(), direct=FakeAdapter()).fallback_enabled is False


def test_env_false_makes_mcp_failure_an_error(monkeypatch):
    monkeypatch.setenv("FALLBACK_ENABLED", "false")
    mcp, direct = FakeAdapter(exception=McpUnavailable("server offline")), FakeAdapter()
    with pytest.raises(McpUnavailable):
        PaymentRouter(mcp=mcp, direct=direct).get_status("pi_allowed123")
    assert direct.calls == 0


def test_fallback_disabled_never_calls_direct_and_skips_breaker():
    mcp, direct = FakeAdapter(exception=McpUnavailable("server offline")), FakeAdapter()
    router = PaymentRouter(mcp=mcp, direct=direct, fallback_enabled=False)
    for _ in range(3):
        with pytest.raises(McpUnavailable):
            router.get_status("pi_allowed123")
        assert router.last_path is None
    # No breaker short-circuit: every request still tries MCP, so recovery is immediate.
    assert (mcp.calls, direct.calls) == (3, 0)
    mcp.exception = None
    assert router.get_status("pi_allowed123") == PAYMENT
    assert router.last_path == "mcp"


def test_fallback_disabled_healthy_mcp_still_works():
    mcp, direct = FakeAdapter(), FakeAdapter()
    router = PaymentRouter(mcp=mcp, direct=direct, fallback_enabled=False)
    assert router.get_status("pi_allowed123") == PAYMENT
    assert router.last_path == "mcp"
    assert direct.calls == 0


@pytest.mark.parametrize("error", [NotAuthorized("no"), ProviderUnavailable("Stripe down")])
def test_fallback_disabled_keeps_non_outage_errors_unchanged(error):
    mcp, direct = FakeAdapter(exception=error), FakeAdapter()
    with pytest.raises(type(error)):
        PaymentRouter(mcp=mcp, direct=direct, fallback_enabled=False).get_status("pi_allowed123")
    assert direct.calls == 0


def test_fallback_enabled_still_falls_back():
    mcp, direct = FakeAdapter(exception=McpUnavailable("server offline")), FakeAdapter()
    router = PaymentRouter(mcp=mcp, direct=direct, fallback_enabled=True)
    assert router.get_status("pi_allowed123") == PAYMENT
    assert router.last_path == "direct_api"


def test_logs_lookup_and_path_lines_for_metric_filters(caplog):
    caplog.set_level("INFO", logger="app.resilience")
    PaymentRouter(mcp=FakeAdapter(), direct=FakeAdapter()).get_status("pi_allowed123")
    messages = [r.getMessage() for r in caplog.records]
    assert "payment_lookup mode=auto" in messages
    assert "payment_status path=mcp" in messages


def test_fallback_disabled_failure_logs_no_path_line(caplog):
    caplog.set_level("INFO", logger="app.resilience")
    router = PaymentRouter(mcp=FakeAdapter(exception=McpUnavailable("x")), direct=FakeAdapter(),
                           fallback_enabled=False)
    with pytest.raises(McpUnavailable):
        router.get_status("pi_allowed123")
    messages = [r.getMessage() for r in caplog.records]
    assert "payment_lookup mode=auto" in messages
    # The McpPathMissing alarm sees a lookup with no MCP answer.
    assert not any(m.startswith("payment_status path=") for m in messages)
