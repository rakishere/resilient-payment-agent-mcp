"""Post-deploy smoke test: prove the deployed agent answers through the MCP path.

Sends one SigV4-signed POST to /chat and exits 0 only if the response is HTTP 200
with "path": "mcp". Anything else (an error, or a correct answer served by the
direct API fallback) exits 1, because a fallback answer would hide a broken MCP path.

    python scripts/smoke_test.py --stack-name resilient-stripe-sandbox --payment-id pi_...
    python scripts/smoke_test.py --url https://<id>.execute-api.<region>.amazonaws.com/Prod/chat --payment-id pi_...
"""
import argparse
import json
import os
import sys

import boto3

from aws_chat import region_from_url, signed_post


def check_response(status_code, body):
    """Return (passed, message) for one /chat response."""
    if status_code != 200:
        return False, f"FAIL: HTTP {status_code}: {json.dumps(body)}"
    if not isinstance(body, dict):
        return False, "FAIL: response is not a JSON object"
    path = body.get("path")
    if path != "mcp":
        return False, (f"FAIL: answer served by path={path!r}, expected 'mcp'. "
                       "The MCP path is broken even though the answer may look correct.")
    status = (body.get("payment") or {}).get("status")
    return True, f"PASS: path=mcp, payment status={status}"


def chat_url_from_stack(stack_name, region):
    stack = boto3.client("cloudformation", region_name=region).describe_stacks(StackName=stack_name)["Stacks"][0]
    for output in stack.get("Outputs", []):
        if output["OutputKey"] == "ChatUrl":
            return output["OutputValue"]
    raise RuntimeError(f"Stack {stack_name} has no ChatUrl output")


def main():
    parser = argparse.ArgumentParser(description="Fail unless the deployed /chat answers via path=mcp")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--url", help="ChatUrl from the SAM outputs")
    target.add_argument("--stack-name", help="Read ChatUrl from this CloudFormation stack")
    parser.add_argument("--payment-id", default=None,
                        help="Allowlisted pi_... ID (default: first ID in ALLOWED_PAYMENT_INTENT_IDS)")
    parser.add_argument("--region", default=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
                        help="Region of the stack (used with --stack-name)")
    parser.add_argument("--with-ai", action="store_true", help="Also exercise Bedrock (costs tokens)")
    args = parser.parse_args()

    payment_id = args.payment_id or os.getenv("ALLOWED_PAYMENT_INTENT_IDS", "").split(",")[0].strip()
    if not payment_id:
        parser.error("Pass --payment-id or set ALLOWED_PAYMENT_INTENT_IDS")
    try:
        url = args.url or chat_url_from_stack(args.stack_name, args.region)
        res = signed_post(url, {"payment_intent_id": payment_id, "use_ai": args.with_ai},
                          region_from_url(url, args.region))
    except Exception as exc:  # any setup or network failure fails the smoke test
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return 1
    try:
        body = res.json()
    except ValueError:
        body = res.text[:200]
    passed, message = check_response(res.status_code, body)
    print(message)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
