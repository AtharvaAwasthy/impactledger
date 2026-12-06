"""Smoke-test a running deployment using only the Python standard library.

Run after applying migrations and starting the API. The test creates two users,
one organization, and representative financial records in the target database.
"""

import json
import os
import secrets
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


class SmokeTestError(RuntimeError):
    pass


def request_json(base_url, method, path, *, payload=None, token=None,
                 idempotency_key=None, expected_status=200):
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key

    request = Request(
        f"{base_url}{path}", data=data, headers=headers, method=method
    )
    try:
        with urlopen(request, timeout=10) as response:
            status = response.status
            body = response.read()
    except HTTPError as error:
        status = error.code
        body = error.read()
    except (URLError, TimeoutError, OSError):
        raise SmokeTestError(f"Could not reach {method} {path}") from None

    if status != expected_status:
        raise SmokeTestError(
            f"Expected HTTP {expected_status} from {method} {path}, got {status}"
        )
    if not body:
        return {}
    try:
        return json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise SmokeTestError(f"Invalid JSON response from {method} {path}") from None


def main():
    base_url = os.getenv("SMOKE_TEST_API_URL", "http://127.0.0.1:8000").rstrip("/")
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise SmokeTestError("SMOKE_TEST_API_URL must be an HTTP(S) base URL")

    request_json(base_url, "GET", "/health")
    request_json(base_url, "GET", "/ready")

    suffix = uuid4().hex
    email = f"smoke-{suffix}@example.invalid"
    password = secrets.token_urlsafe(32)
    request_json(
        base_url,
        "POST",
        "/auth/register",
        payload={"email": email, "password": password, "full_name": "Smoke Test"},
        expected_status=201,
    )
    login = request_json(
        base_url,
        "POST",
        "/auth/login",
        payload={"email": email, "password": password},
    )
    token = login.get("access_token")
    if not token:
        raise SmokeTestError("Login response did not include an access token")

    organization = request_json(
        base_url,
        "POST",
        "/organizations",
        payload={"name": f"Smoke Test {suffix}"},
        token=token,
        expected_status=201,
    )
    organization_id = organization["id"]
    project = request_json(
        base_url,
        "POST",
        "/projects",
        payload={
            "organization_id": organization_id,
            "name": "Smoke Project",
            "budget_minor": 1000,
        },
        token=token,
        expected_status=201,
    )
    cash = request_json(
        base_url,
        "POST",
        "/accounts",
        payload={
            "organization_id": organization_id,
            "code": "SMOKE-CASH",
            "name": "Smoke Cash",
            "account_type": "asset",
        },
        token=token,
        expected_status=201,
    )
    revenue = request_json(
        base_url,
        "POST",
        "/accounts",
        payload={
            "organization_id": organization_id,
            "code": "SMOKE-REV",
            "name": "Smoke Contributions",
            "account_type": "revenue",
        },
        token=token,
        expected_status=201,
    )
    expense = request_json(
        base_url,
        "POST",
        "/accounts",
        payload={
            "organization_id": organization_id,
            "code": "SMOKE-EXP",
            "name": "Smoke Expense",
            "account_type": "expense",
            "project_id": project["id"],
        },
        token=token,
        expected_status=201,
    )
    request_json(
        base_url,
        "POST",
        "/journal-entries",
        payload={
            "organization_id": organization_id,
            "reference": f"SMOKE-{suffix}",
            "description": "Synthetic smoke-test funding",
            "lines": [
                {"account_id": cash["id"], "debit_minor": 1000},
                {"account_id": revenue["id"], "credit_minor": 1000},
            ],
        },
        token=token,
        expected_status=201,
    )
    request_json(
        base_url,
        "POST",
        "/allocations",
        payload={
            "organization_id": organization_id,
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 1000,
            "note": "Smoke test",
        },
        token=token,
        expected_status=201,
    )
    request_json(
        base_url,
        "POST",
        "/expenditures",
        payload={
            "organization_id": organization_id,
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 1,
            "category": "Smoke test",
        },
        token=token,
        idempotency_key=f"smoke-{suffix}",
        expected_status=201,
    )

    outsider_email = f"smoke-outsider-{suffix}@example.invalid"
    outsider = request_json(
        base_url,
        "POST",
        "/auth/register",
        payload={
            "email": outsider_email,
            "password": secrets.token_urlsafe(32),
            "full_name": "Smoke Outsider",
        },
        expected_status=201,
    )
    request_json(
        base_url,
        "GET",
        f"/projects?organization_id={organization_id}",
        token=outsider["access_token"],
        expected_status=403,
    )

    print("ImpactLedger production smoke test passed.")


if __name__ == "__main__":
    try:
        main()
    except SmokeTestError as error:
        print(f"ImpactLedger production smoke test failed: {error}", file=sys.stderr)
        sys.exit(1)
