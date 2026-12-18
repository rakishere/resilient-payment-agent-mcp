"""Pass/fail rules of scripts/smoke_test.py (no network calls)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from aws_chat import region_from_url  # noqa: E402
from smoke_test import check_response  # noqa: E402

GOOD = {"answer": "ok", "payment": {"status": "succeeded"}, "path": "mcp"}


def test_passes_only_on_http_200_and_path_mcp():
    passed, message = check_response(200, GOOD)
    assert passed and "path=mcp" in message


def test_fails_when_answer_came_from_fallback():
    passed, message = check_response(200, {**GOOD, "path": "direct_api"})
    assert not passed and "direct_api" in message


def test_fails_on_http_error():
    passed, _ = check_response(503, {"error": "MCP_UNAVAILABLE"})
    assert not passed


def test_fails_on_missing_path_or_non_object():
    assert not check_response(200, {"answer": "ok"})[0]
    assert not check_response(200, "not json")[0]


def test_region_read_from_api_gateway_url():
    assert region_from_url("https://abc123.execute-api.eu-west-1.amazonaws.com/Prod/chat") == "eu-west-1"
    assert region_from_url("http://localhost/chat", "us-east-1") == "us-east-1"
