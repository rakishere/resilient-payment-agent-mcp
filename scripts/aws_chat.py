"""Call the AWS_IAM-protected API Gateway /chat URL using local AWS credentials."""
import argparse
import json
import os
import re

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
import httpx


def region_from_url(url, default=None):
    """API Gateway hosts look like <id>.execute-api.<region>.amazonaws.com."""
    match = re.search(r"\.execute-api\.([a-z0-9-]+)\.amazonaws\.com", url)
    return match.group(1) if match else (default or os.getenv("AWS_DEFAULT_REGION", "us-east-1"))


def signed_post(url, body, region, timeout=30):
    """POST a JSON body to an IAM-protected API Gateway URL, signed with SigV4."""
    credentials = boto3.Session().get_credentials()
    if credentials is None:
        raise RuntimeError("Configure AWS CLI credentials first (aws configure or aws sso login)")
    payload = json.dumps(body).encode()
    req = AWSRequest(method="POST", url=url, data=payload, headers={"Content-Type": "application/json"})
    SigV4Auth(credentials.get_frozen_credentials(), "execute-api", region).add_auth(req)
    with httpx.Client(timeout=timeout) as client:
        return client.post(url, content=payload, headers=dict(req.headers))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="ChatUrl from SAM output")
    parser.add_argument("--payment-id", required=True)
    parser.add_argument("--no-ai", action="store_true")
    parser.add_argument("--region", default=None, help="Defaults to the Region in the URL")
    args = parser.parse_args()
    try:
        res = signed_post(args.url, {"payment_intent_id": args.payment_id, "use_ai": not args.no_ai},
                          args.region or region_from_url(args.url))
    except RuntimeError as exc:
        parser.error(str(exc))
    print("HTTP", res.status_code)
    try:
        print(json.dumps(res.json(), indent=2))
    except ValueError:
        print(res.text)
    res.raise_for_status()


if __name__ == "__main__":
    main()
