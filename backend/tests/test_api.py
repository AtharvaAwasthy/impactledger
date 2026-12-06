
import importlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.security import hash_password, verify_password

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """
    Give every test its own SQLite database so tests remain isolated.
    """
    monkeypatch.setenv(
        "DATABASE_URL",
        f"sqlite:///{tmp_path / 'test.db'}",
    )
    monkeypatch.setenv(
        "JWT_SECRET_KEY", "impactledger-tests-jwt-secret-key-2026"
    )

    import app.database
    import app.models
    import app.auth
    import app.main

    importlib.reload(app.database)
    importlib.reload(app.models)
    importlib.reload(app.auth)
    importlib.reload(app.main)

    app.database.Base.metadata.create_all(
        bind=app.database.engine
    )

    from app.auth import create_access_token
    from app.models import User

    with app.database.SessionLocal() as db:
        test_user = User(
            email="default-test-user@example.test",
            password_hash="unused-in-api-tests",
            full_name="Default API Test User",
            is_active=True,
        )
        db.add(test_user)
        db.commit()
        db.refresh(test_user)
        access_token = create_access_token(test_user.id)

    with TestClient(app.main.app) as test_client:
        test_client.headers["Authorization"] = f"Bearer {access_token}"
        yield test_client

    app.database.Base.metadata.drop_all(
        bind=app.database.engine
    )
    app.database.engine.dispose()


def setup(client):
    """
    Create an organization, project, accounts and an initial
    donation of 500,000 minor units.
    """
    response = client.post(
        "/organizations",
        json={"name": "Test NGO"},
    )
    assert response.status_code == 201, response.text
    org = response.json()

    response = client.post(
        "/projects",
        json={
            "organization_id": org["id"],
            "name": "School Kits",
            "description": "Providing school supplies",
            "budget_minor": 500000,
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()

    response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "1000",
            "name": "Bank Account",
            "account_type": "asset",
            "restricted": False,
        },
    )
    assert response.status_code == 201, response.text
    cash = response.json()

    response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "4000",
            "name": "Restricted Donations",
            "account_type": "revenue",
            "restricted": True,
        },
    )
    assert response.status_code == 201, response.text
    revenue = response.json()

    response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "5000",
            "name": "Program Expenses",
            "account_type": "expense",
            "restricted": False,
            "project_id": project["id"],
        },
    )
    assert response.status_code == 201, response.text
    expense = response.json()

    response = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "DONATION-001",
            "description": "Initial donation",
            "lines": [
                {
                    "account_id": cash["id"],
                    "debit_minor": 500000,
                    "credit_minor": 0,
                    "project_id": project["id"],
                    "memo": "Donation received",
                },
                {
                    "account_id": revenue["id"],
                    "debit_minor": 0,
                    "credit_minor": 500000,
                    "project_id": project["id"],
                    "memo": "Donation income",
                },
            ],
        },
    )
    assert response.status_code == 201, response.text

    return org, project, cash, expense


def test_health(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_authenticated_profile_and_organization_list_are_membership_scoped(client):
    profile = client.get("/auth/me")
    assert profile.status_code == 200
    assert isinstance(profile.json()["id"], int)
    assert profile.json()["id"] > 0
    assert profile.json() == {
        "id": profile.json()["id"],
        "email": "default-test-user@example.test",
        "full_name": "Default API Test User",
    }

    created = client.post("/organizations", json={"name": "Listed Organization"})
    assert created.status_code == 201, created.text
    assert client.get("/organizations").json() == [
        {"id": created.json()["id"], "name": "Listed Organization", "role": "owner"}
    ]

    import app.database as database
    from app.auth import create_access_token
    from app.models import User

    with database.SessionLocal() as db:
        other_user = User(
            email="organization-outsider@example.test",
            password_hash="unused-in-api-tests",
            full_name="Organization Outsider",
            is_active=True,
        )
        db.add(other_user)
        db.commit()
        db.refresh(other_user)
        token = create_access_token(other_user.id)

    outsider_organizations = client.get(
        "/organizations", headers={"Authorization": f"Bearer {token}"}
    )
    assert outsider_organizations.status_code == 200
    assert outsider_organizations.json() == []


def test_readiness_checks_database_without_exposing_connection_errors(
    client, monkeypatch, caplog
):
    import app.main as main
    from sqlalchemy.exc import OperationalError

    def unavailable_database():
        raise OperationalError(
            "SELECT 1", {}, RuntimeError("database-password-marker")
        )

    with monkeypatch.context() as patcher:
        patcher.setattr(main.engine, "connect", unavailable_database)
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert "database-password-marker" not in response.text
    assert "database-password-marker" not in caplog.text


def test_cors_uses_configured_origins_and_rejects_unlisted_origins(client):
    import app.main as main

    configured_origins = main.settings.cors_allowed_origins
    allowed_origin = configured_origins[0] if configured_origins else None
    if allowed_origin:
        response = client.options(
            "/projects",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert response.headers.get("access-control-allow-origin") == allowed_origin

    unlisted_origin = "https://unlisted-origin.invalid"
    if unlisted_origin not in configured_origins:
        response = client.options(
            "/projects",
            headers={
                "Origin": unlisted_origin,
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in response.headers


def test_validation_errors_do_not_echo_password_input(client):
    password_marker = "sensitive-password-marker-" + ("x" * 140)

    response = client.post(
        "/auth/register",
        json={
            "email": "validation@example.test",
            "password": password_marker,
            "full_name": "Validation Test",
        },
    )

    assert response.status_code == 422
    assert password_marker not in response.text
    assert '"input"' not in response.text


def test_internal_errors_are_sanitized_and_not_logged_with_details(
    client, monkeypatch, caplog
):
    from fastapi.testclient import TestClient

    import app.main as main

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("database-password-marker")

    monkeypatch.setattr(main, "audit", fail_audit)
    caplog.set_level("ERROR", logger="impactledger")

    with TestClient(main.app, raise_server_exceptions=False) as test_client:
        response = test_client.post(
            "/organizations",
            json={"name": "Sanitized Error Organization"},
            headers=client.headers,
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "database-password-marker" not in response.text
    assert "database-password-marker" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_audit_log_records_authenticated_user_id(client):
    import app.database as database
    from app.models import AuditLog, User

    organization = client.post(
        "/organizations", json={"name": "Audit Actor Organization"}
    )
    assert organization.status_code == 201, organization.text

    with database.SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == "default-test-user@example.test")
        )
        log = db.scalar(
            select(AuditLog).where(
                AuditLog.organization_id == organization.json()["id"]
            )
        )

    assert log.actor == f"user:{user.id}"


def test_rejects_unbalanced_journal(client):
    org, project, cash, expense = setup(client)

    response = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "INVALID-001",
            "description": "Unbalanced journal",
            "lines": [
                {
                    "account_id": expense["id"],
                    "debit_minor": 10000,
                    "credit_minor": 0,
                    "project_id": project["id"],
                },
                {
                    "account_id": cash["id"],
                    "debit_minor": 0,
                    "credit_minor": 5000,
                    "project_id": project["id"],
                },
            ],
        },
    )

    assert response.status_code == 422


def test_allocation_and_expenditure(client):
    org, project, cash, expense = setup(client)

    response = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 200000,
            "note": "School kits",
        },
    )

    assert response.status_code == 201, response.text

    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 50000,
            "category": "Learning materials",
            "vendor_reference": "INV-1",
        },
    )

    assert response.status_code == 201, response.text

    transparency = client.get("/transparency/projects")
    assert transparency.status_code == 200

    project_data = next(
        item
        for item in transparency.json()
        if item["project_id"] == project["id"]
    )

    assert project_data["allocated_minor"] == 200000
    assert project_data["spent_minor"] == 50000
    assert project_data["remaining_allocation_minor"] == 150000

    allocations = client.get(f"/allocations?organization_id={org['id']}")
    assert allocations.status_code == 200
    assert allocations.json()[0]["project_id"] == project["id"]
    assert allocations.json()[0]["source_account_id"] == cash["id"]
    assert allocations.json()[0]["amount_minor"] == 200000

    expenditures = client.get(f"/expenditures?organization_id={org['id']}")
    assert expenditures.status_code == 200
    assert expenditures.json()[0]["project_id"] == project["id"]
    assert expenditures.json()[0]["expense_account_id"] == expense["id"]
    assert expenditures.json()[0]["amount_minor"] == 50000


def test_rejects_overallocation(client):
    org, project, cash, expense = setup(client)

    response = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 600000,
            "note": "Exceeds available funds",
        },
    )

    assert response.status_code == 422


def test_expenditure_rollback_on_audit_failure(client, monkeypatch):
    import app.main as main

    org, project, cash, expense = setup(client)

    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 200000,
            "note": "Rollback test",
        },
    )
    assert allocation.status_code == 201, allocation.text

    def failing_audit(
        db, org_id, action, kind, entity_id, details, *, actor_user_id
    ):
        from app.models import AuditLog

        db.add(
            AuditLog(
                organization_id=org_id,
                actor=f"user:{actor_user_id}",
                action=action,
                entity_type=kind,
                entity_id=str(entity_id),
                details="{}",
            )
        )
        raise RuntimeError("Simulated audit failure")

    monkeypatch.setattr(main, "audit", failing_audit)

    with pytest.raises(RuntimeError, match="Simulated audit failure"):
        client.post(
            "/expenditures",
            json={
                "organization_id": org["id"],
                "project_id": project["id"],
                "expense_account_id": expense["id"],
                "cash_account_id": cash["id"],
                "amount_minor": 50000,
                "category": "Rollback test",
                "vendor_reference": "ROLLBACK-1",
            },
        )

    journals = client.get("/journal-entries")
    assert journals.status_code == 200

    expenditure_journals = [
        entry
        for entry in journals.json()
        if entry["reference"].startswith("EXP-")
    ]
    assert expenditure_journals == []

    transparency = client.get("/transparency/projects")
    project_data = next(
        item
        for item in transparency.json()
        if item["project_id"] == project["id"]
    )

    assert project_data["spent_minor"] == 0
    assert project_data["remaining_allocation_minor"] == 200000

    audit_logs = client.get("/audit-logs")
    assert audit_logs.status_code == 200

    expenditure_audits = [
        item
        for item in audit_logs.json()
        if item["action"] == "expenditure.recorded"
    ]
    assert expenditure_audits == []


def test_project_creation_rolls_back_if_audit_fails(client, monkeypatch):
    import app.main as main
    from app.database import SessionLocal
    from app.models import Project

    org, _, _, _ = setup(client)

    def failing_audit(*args, **kwargs):
        raise RuntimeError("Simulated audit failure")

    monkeypatch.setattr(main, "audit", failing_audit)

    with pytest.raises(RuntimeError, match="Simulated audit failure"):
        client.post(
            "/projects",
            json={
                "organization_id": org["id"],
                "name": "Audit Failure Test",
                "description": "Must not be persisted",
                "budget_minor": 100000,
            },
        )

    # The project must not exist after the failed transaction.
    with SessionLocal() as db:
        project = (
            db.query(Project)
            .filter(Project.name == "Audit Failure Test")
            .first()
        )

        assert project is None


def test_expenditure_idempotency(client):
    org, project, cash, expense = setup(client)

    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 200000,
            "note": "Idempotency test",
        },
    )
    assert allocation.status_code == 201, allocation.text

    payload = {
        "organization_id": org["id"],
        "project_id": project["id"],
        "expense_account_id": expense["id"],
        "cash_account_id": cash["id"],
        "amount_minor": 50000,
        "category": "Learning materials",
        "vendor_reference": "INV-IDEMPOTENT",
    }

    headers = {"Idempotency-Key": "test-expenditure-001"}

    first = client.post(
        "/expenditures",
        json=payload,
        headers=headers,
    )
    assert first.status_code == 201, first.text

    second = client.post(
        "/expenditures",
        json=payload,
        headers=headers,
    )
    assert second.status_code == 201, second.text

    assert first.json()["id"] == second.json()["id"]

    transparency = client.get("/transparency/projects")
    project_data = next(
        item
        for item in transparency.json()
        if item["project_id"] == project["id"]
    )

    assert project_data["spent_minor"] == 50000
    assert project_data["remaining_allocation_minor"] == 150000

    different_payload = {
        **payload,
        "amount_minor": 60000,
    }

    conflict = client.post(
        "/expenditures",
        json=different_payload,
        headers=headers,
    )

    assert conflict.status_code == 409


def test_concurrent_expenditures_cannot_overspend_allocation(client):
    import app.main as main

    org, project, cash, expense = setup(client)

    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 100000,
            "note": "Concurrency test allocation",
        },
    )
    assert allocation.status_code == 201, allocation.text

    barrier = Barrier(2)

    def make_expenditure(reference):
        payload = {
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 70000,
            "category": "Concurrency test",
            "vendor_reference": reference,
        }

        # Each worker uses its own TestClient and therefore its own
        # request/session context, while sharing the same test database.
        with TestClient(main.app, headers=client.headers) as worker_client:
            barrier.wait(timeout=10)
            return worker_client.post(
                "/expenditures",
                json=payload,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(make_expenditure, "CONCURRENT-1"),
            executor.submit(make_expenditure, "CONCURRENT-2"),
        ]

        responses = [future.result(timeout=30) for future in futures]

    statuses = sorted(response.status_code for response in responses)

    assert statuses == [201, 422], [
        (response.status_code, response.text)
        for response in responses
    ]

    transparency = client.get("/transparency/projects")
    assert transparency.status_code == 200

    project_data = next(
        item
        for item in transparency.json()
        if item["project_id"] == project["id"]
    )

    assert project_data["spent_minor"] == 70000
    assert project_data["remaining_allocation_minor"] == 30000


def test_rejects_allocation_exceeding_project_budget(client):
    org, project, cash, expense = setup(client)

    # Project budget is 500,000 minor units.
    first = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 400000,
            "note": "First allocation",
        },
    )
    assert first.status_code == 201, first.text

    # Only 100,000 remains in the project budget.
    second = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 200000,
            "note": "Exceeds remaining budget",
        },
    )

    assert second.status_code == 422
    assert second.json()["detail"] == (
        "Allocation exceeds remaining project budget"
    )

    transparency = client.get("/transparency/projects")
    project_data = next(
        item
        for item in transparency.json()
        if item["project_id"] == project["id"]
    )

    assert project_data["allocated_minor"] == 400000


def test_concurrent_allocations_cannot_exceed_project_budget(client):
    import app.main as main

    org, project, cash, expense = setup(client)

    barrier = Barrier(2)

    def make_allocation(reference):
        payload = {
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 300000,
            "note": reference,
        }

        with TestClient(main.app, headers=client.headers) as worker_client:
            barrier.wait(timeout=10)
            return worker_client.post(
                "/allocations",
                json=payload,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(make_allocation, "CONCURRENT-ALLOC-1"),
            executor.submit(make_allocation, "CONCURRENT-ALLOC-2"),
        ]

        responses = [future.result(timeout=30) for future in futures]

    statuses = sorted(response.status_code for response in responses)

    assert statuses == [201, 422], [
        (response.status_code, response.text)
        for response in responses
    ]

    transparency = client.get("/transparency/projects")
    project_data = next(
        item
        for item in transparency.json()
        if item["project_id"] == project["id"]
    )

    assert project_data["allocated_minor"] == 300000
    assert project_data["unallocated_budget_minor"] == 200000



def test_rejects_journal_account_from_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_account = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "1000",
            "name": "Other Bank",
            "account_type": "asset",
        },
    ).json()

    response = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "CROSS-ORG-ACCOUNT",
            "description": "Cross organization account test",
            "lines": [
                {
                    "account_id": other_account["id"],
                    "debit_minor": 1000,
                    "credit_minor": 0,
                },
                {
                    "account_id": cash["id"],
                    "debit_minor": 0,
                    "credit_minor": 1000,
                },
            ],
        },
    )

    assert response.status_code == 422


def test_rejects_journal_project_from_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Other Project",
            "description": "Different organization",
            "budget_minor": 100000,
        },
    ).json()

    response = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "CROSS-ORG-PROJECT",
            "description": "Cross organization project test",
            "lines": [
                {
                    "account_id": expense["id"],
                    "debit_minor": 1000,
                    "credit_minor": 0,
                    "project_id": other_project["id"],
                },
                {
                    "account_id": cash["id"],
                    "debit_minor": 0,
                    "credit_minor": 1000,
                    "project_id": project["id"],
                },
            ],
        },
    )

    assert response.status_code == 422


def test_rejects_allocation_to_project_from_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Other Project",
            "description": "Different organization",
            "budget_minor": 100000,
        },
    ).json()

    response = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": other_project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 10000,
            "note": "Cross organization allocation",
        },
    )

    assert response.status_code == 404


def test_rejects_allocation_from_account_in_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_account = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "1000",
            "name": "Other Bank",
            "account_type": "asset",
        },
    ).json()

    response = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": other_account["id"],
            "amount_minor": 10000,
            "note": "Cross organization account allocation",
        },
    )

    assert response.status_code == 422


def test_rejects_expenditure_for_project_from_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Other Project",
            "description": "Different organization",
            "budget_minor": 100000,
        },
    ).json()

    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": other_project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 1000,
            "category": "Supplies",
            "vendor_reference": "TEST-001",
        },
    )

    assert response.status_code == 404


def test_rejects_expenditure_with_expense_account_from_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_expense = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "5000",
            "name": "Other Expenses",
            "account_type": "expense",
            "restricted": False,
        },
    ).json()

    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": other_expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 1000,
            "category": "Supplies",
            "vendor_reference": "TEST-002",
        },
    )

    assert response.status_code == 422


def test_rejects_expenditure_with_cash_account_from_another_organization(client):
    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Other NGO"},
    ).json()

    other_cash = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "1000",
            "name": "Other Bank",
            "account_type": "asset",
            "restricted": False,
        },
    ).json()

    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": other_cash["id"],
            "amount_minor": 1000,
            "category": "Supplies",
            "vendor_reference": "TEST-003",
        },
    )

    assert response.status_code == 422


def test_database_rejects_journal_line_with_foreign_organization_account(client):
    from app.database import SessionLocal
    from app.models import JournalEntry, JournalLine

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Journal Foreign Org"},
    ).json()

    other_account = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "1000",
            "name": "Foreign Bank",
            "account_type": "asset",
        },
    ).json()

    db = SessionLocal()
    try:
        entry = db.query(JournalEntry).filter_by(
            organization_id=org["id"]
        ).first()

        db.add(
            JournalLine(
                organization_id=org["id"],
                entry_id=entry.id,
                account_id=other_account["id"],
                project_id=None,
                debit_minor=1000,
                credit_minor=0,
                memo="Direct database ownership test",
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()
    finally:
        db.close()

def test_database_rejects_zero_value_journal_line(client):
    from app.database import SessionLocal
    from app.models import JournalEntry, JournalLine

    org, project, cash, expense = setup(client)

    db = SessionLocal()
    try:
        entry = db.query(JournalEntry).filter_by(
            organization_id=org["id"]
        ).first()

        db.add(
            JournalLine(
                organization_id=org["id"],
                entry_id=entry.id,
                account_id=cash["id"],
                project_id=None,
                debit_minor=0,
                credit_minor=0,
                memo="Zero-value journal line test",
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()
    finally:
        db.close()

def test_database_rejects_allocation_with_foreign_organization_project(client):
    from app.database import SessionLocal
    from app.models import Allocation

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Allocation Foreign Org"},
    ).json()

    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Foreign Project",
            "description": "Different organization",
            "budget_minor": 100000,
        },
    ).json()

    db = SessionLocal()
    try:
        db.add(
            Allocation(
                organization_id=org["id"],
                project_id=other_project["id"],
                source_account_id=cash["id"],
                amount_minor=10000,
                note="Direct database ownership test",
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()
    finally:
        db.close()


def test_database_rejects_expenditure_with_foreign_organization_cash_account(client):
    from app.database import SessionLocal
    from app.models import Expenditure, JournalEntry

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Expenditure Foreign Org"},
    ).json()

    other_cash = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "1000",
            "name": "Foreign Cash Account",
            "account_type": "asset",
        },
    ).json()

    db = SessionLocal()
    try:
        entry = db.query(JournalEntry).filter_by(
            organization_id=org["id"]
        ).first()

        db.add(
            Expenditure(
                organization_id=org["id"],
                project_id=project["id"],
                expense_account_id=expense["id"],
                cash_account_id=other_cash["id"],
                journal_entry_id=entry.id,
                amount_minor=1000,
                category="Direct database test",
                vendor_reference="DB-TEST-001",
                idempotency_key=None,
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()
    finally:
        db.close()


def test_database_rejects_account_with_foreign_organization_project(client):
    from app.database import SessionLocal
    from app.models import Account

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Account Foreign Org"},
    ).json()

    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Foreign Account Project",
            "description": "Different organization",
            "budget_minor": 100000,
        },
    ).json()

    db = SessionLocal()
    try:
        db.add(
            Account(
                organization_id=org["id"],
                code="9000",
                name="Invalid Cross-Organization Account",
                account_type="expense",
                restricted=False,
                project_id=other_project["id"],
                active=True,
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()
    finally:
        db.close()


def test_rejects_restricted_funds_for_wrong_project(client):
    org, project, cash, expense = setup(client)

    # Create a second project in the same organization.
    other_project_response = client.post(
        "/projects",
        json={
            "organization_id": org["id"],
            "name": "Healthcare Support",
            "description": "Medical assistance",
            "budget_minor": 200000,
        },
    )
    assert other_project_response.status_code == 201
    other_project = other_project_response.json()

    # Create restricted cash designated for the original project.
    restricted_cash_response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "1010",
            "name": "Restricted School Fund",
            "account_type": "asset",
            "restricted": True,
            "project_id": project["id"],
        },
    )
    assert restricted_cash_response.status_code == 201
    restricted_cash = restricted_cash_response.json()

    # Attempt to allocate it to the other project.
    response = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": other_project["id"],
            "source_account_id": restricted_cash["id"],
            "amount_minor": 10000,
            "note": "Invalid restricted allocation",
        },
    )

    assert response.status_code == 422
    assert "designated project" in response.json()["detail"]


def test_rejects_restricted_account_without_project_designation(client):
    org, project, cash, expense = setup(client)

    restricted_cash_response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "1020",
            "name": "Undesignated Restricted Fund",
            "account_type": "asset",
            "restricted": True,
        },
    )
    assert restricted_cash_response.status_code == 201
    restricted_cash = restricted_cash_response.json()

    response = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": restricted_cash["id"],
            "amount_minor": 10000,
            "note": "Undesignated restricted allocation",
        },
    )

    assert response.status_code == 422
    assert "designated to a project" in response.json()["detail"]


def test_rejects_expenditure_using_unallocated_cash_account(client):
    org, project, cash, expense = setup(client)

    # Create a second project.
    other_project_response = client.post(
        "/projects",
        json={
            "organization_id": org["id"],
            "name": "Healthcare Support",
            "description": "Medical assistance",
            "budget_minor": 200000,
        },
    )
    assert other_project_response.status_code == 201
    other_project = other_project_response.json()
    other_expense_response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "5010",
            "name": "Healthcare Expenses",
            "account_type": "expense",
            "restricted": False,
            "project_id": other_project["id"],
        },
    )
    assert other_expense_response.status_code == 201
    other_expense = other_expense_response.json()

    # Create a second cash account with available funds.
    other_cash_response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "1010",
            "name": "Other Bank Account",
            "account_type": "asset",
            "restricted": False,
        },
    )
    assert other_cash_response.status_code == 201
    other_cash = other_cash_response.json()

    # Allocate the original cash account to the original project.
    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 100000,
            "note": "Original project allocation",
        },
    )
    assert allocation.status_code == 201, allocation.text

    # Attempt expenditure against another project using unrelated cash.
    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": other_project["id"],
            "expense_account_id": other_expense["id"],
            "cash_account_id": other_cash["id"],
            "amount_minor": 10000,
            "category": "Invalid spending",
        },
    )

    assert response.status_code == 422
    assert "remaining project allocation" in response.json()["detail"]


def test_rejects_spending_from_another_cash_accounts_allocation(client):
    org, project, cash, expense = setup(client)

    # Create another cash account.
    second_cash_response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "1010",
            "name": "Secondary Bank Account",
            "account_type": "asset",
            "restricted": False,
        },
    )
    assert second_cash_response.status_code == 201
    second_cash = second_cash_response.json()

    # Allocate funds from the original cash account.
    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 100000,
            "note": "Original source allocation",
        },
    )
    assert allocation.status_code == 201, allocation.text

    # Attempt to spend from the second account, which has no allocation.
    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": second_cash["id"],
            "amount_minor": 10000,
            "category": "Invalid source spending",
        },
    )

    assert response.status_code == 422
    assert "selected cash account" in response.json()["detail"]


def test_concurrent_projects_can_spend_from_shared_unrestricted_cash(client):
    import app.main as main

    org, project_a, cash, expense_a = setup(client)

    # Create a second project.
    project_b_response = client.post(
        "/projects",
        json={
            "organization_id": org["id"],
            "name": "Healthcare Support",
            "description": "Medical assistance",
            "budget_minor": 500000,
        },
    )
    assert project_b_response.status_code == 201
    project_b = project_b_response.json()

    # Create a separate expense account for project B.
    expense_b_response = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "5010",
            "name": "Healthcare Expenses",
            "account_type": "expense",
            "restricted": False,
            "project_id": project_b["id"],
        },
    )
    assert expense_b_response.status_code == 201
    expense_b = expense_b_response.json()

    # Allocate the same unrestricted cash account to both projects.
    for project in (project_a, project_b):
        allocation = client.post(
            "/allocations",
            json={
                "organization_id": org["id"],
                "project_id": project["id"],
                "source_account_id": cash["id"],
                "amount_minor": 250000,
                "note": "Shared unrestricted funding",
            },
        )
        assert allocation.status_code == 201, allocation.text

    barrier = Barrier(2)

    def make_expenditure(project, expense, reference):
        payload = {
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 250000,
            "category": "Shared cash concurrency test",
            "vendor_reference": reference,
        }

        with TestClient(main.app, headers=client.headers) as worker_client:
            barrier.wait(timeout=10)
            return worker_client.post(
                "/expenditures",
                json=payload,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                make_expenditure, project_a, expense_a, "SHARED-CASH-A"
            ),
            executor.submit(
                make_expenditure, project_b, expense_b, "SHARED-CASH-B"
            ),
        ]

        responses = [future.result(timeout=30) for future in futures]

    assert [response.status_code for response in responses] == [201, 201], [
        (response.status_code, response.text)
        for response in responses
    ]

    # The shared cash account should now be fully spent.
    from app.database import SessionLocal
    from app.models import Account

    with SessionLocal() as db:
        refreshed_cash = db.get(Account, cash["id"])
        assert main.balance(db, refreshed_cash) == 0


def test_rejected_expenditure_creates_no_financial_records(client):
    from app.database import SessionLocal
    from app.models import AuditLog, Expenditure, JournalEntry, JournalLine

    org, project, cash, expense = setup(client)

    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 100000,
            "note": "Atomicity test allocation",
        },
    )
    assert allocation.status_code == 201, allocation.text

    # Snapshot record counts after the valid allocation.
    with SessionLocal() as db:
        before = {
            "expenditures": db.query(Expenditure).count(),
            "journal_entries": db.query(JournalEntry).count(),
            "journal_lines": db.query(JournalLine).count(),
            "audit_logs": db.query(AuditLog).count(),
        }

    # Attempt to spend more than the available allocation.
    response = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 100001,
            "category": "Atomicity test",
            "vendor_reference": "ATOMICITY-FAIL-001",
        },
    )

    assert response.status_code == 422, response.text

    # Verify that the rejected request created no records.
    with SessionLocal() as db:
        after = {
            "expenditures": db.query(Expenditure).count(),
            "journal_entries": db.query(JournalEntry).count(),
            "journal_lines": db.query(JournalLine).count(),
            "audit_logs": db.query(AuditLog).count(),
        }

    assert after == before, {
        "before": before,
        "after": after,
    }


def test_account_creation_rolls_back_if_audit_fails(client, monkeypatch):
    import app.main as main
    from app.database import SessionLocal
    from app.models import Account

    org, _, _, _ = setup(client)

    def failing_audit(*args, **kwargs):
        raise RuntimeError("Simulated audit failure")

    monkeypatch.setattr(main, "audit", failing_audit)

    with pytest.raises(RuntimeError, match="Simulated audit failure"):
        client.post(
            "/accounts",
            json={
                "organization_id": org["id"],
                "code": "AUDIT-FAIL-001",
                "name": "Must Not Persist",
                "account_type": "asset",
            },
        )

    with SessionLocal() as db:
        account = (
            db.query(Account)
            .filter(
                Account.organization_id == org["id"],
                Account.code == "AUDIT-FAIL-001",
            )
            .first()
        )

        assert account is None


def test_organization_creation_rolls_back_if_audit_fails(client, monkeypatch):
    import app.main as main
    from app.database import SessionLocal
    from app.models import Organization

    def failing_audit(*args, **kwargs):
        raise RuntimeError("Simulated audit failure")

    monkeypatch.setattr(main, "audit", failing_audit)

    with pytest.raises(RuntimeError, match="Simulated audit failure"):
        client.post(
            "/organizations",
            json={"name": "Audit Failure Organization"},
        )

    with SessionLocal() as db:
        organization = (
            db.query(Organization)
            .filter(
                Organization.name == "Audit Failure Organization"
            )
            .first()
        )

        assert organization is None


def test_journal_rejects_project_account_without_matching_project(client):
    org, project, cash, expense = setup(client)

    designated_account = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "PROJECT-EXP-001",
            "name": "Project Designated Expense",
            "account_type": "expense",
            "project_id": project["id"],
        },
    )
    assert designated_account.status_code == 201, designated_account.text

    response = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "PROJECT-MISMATCH-001",
            "description": "Invalid project account usage",
            "lines": [
                {
                    "account_id": designated_account.json()["id"],
                    "debit_minor": 10000,
                    "credit_minor": 0,
                    "project_id": None,
                },
                {
                    "account_id": cash["id"],
                    "debit_minor": 0,
                    "credit_minor": 10000,
                    "project_id": None,
                },
            ],
        },
    )

    assert response.status_code == 422, response.text


def test_journal_rejects_account_designated_for_another_project(client):
    org, project_a, cash, expense = setup(client)

    project_b_response = client.post(
        "/projects",
        json={
            "organization_id": org["id"],
            "name": "Second Integrity Project",
            "description": "Project mismatch test",
            "budget_minor": 100000,
        },
    )
    assert project_b_response.status_code == 201, project_b_response.text
    project_b_id = project_b_response.json()["id"]

    designated_account = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "PROJECT-A-EXP",
            "name": "Project A Expense",
            "account_type": "expense",
            "project_id": project_a["id"],
        },
    )
    assert designated_account.status_code == 201, designated_account.text

    response = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "PROJECT-CROSS-001",
            "description": "Wrong project designation",
            "lines": [
                {
                    "account_id": designated_account.json()["id"],
                    "debit_minor": 10000,
                    "credit_minor": 0,
                    "project_id": project_b_id,
                },
                {
                    "account_id": cash["id"],
                    "debit_minor": 0,
                    "credit_minor": 10000,
                    "project_id": project_b_id,
                },
            ],
        },
    )

    assert response.status_code == 422, response.text

def test_database_rejects_allocation_with_foreign_organization_source_account(client):
    from app.database import SessionLocal
    from app.models import Allocation

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Foreign Source Organization"},
    ).json()

    other_cash = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "FOREIGN-CASH",
            "name": "Foreign Cash",
            "account_type": "asset",
        },
    ).json()

    with SessionLocal() as db:
        db.add(
            Allocation(
                organization_id=org["id"],
                project_id=project["id"],
                source_account_id=other_cash["id"],
                amount_minor=10000,
                note="Direct database ownership test",
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()


def test_database_rejects_expenditure_with_foreign_organization_project(client):
    from app.database import SessionLocal
    from app.models import Expenditure

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Foreign Expenditure Organization"},
    ).json()

    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Foreign Expenditure Project",
            "budget_minor": 100000,
        },
    ).json()

    with SessionLocal() as db:
        db.add(
            Expenditure(
                organization_id=org["id"],
                project_id=other_project["id"],
                expense_account_id=expense["id"],
                cash_account_id=cash["id"],
                amount_minor=10000,
                category="Integrity test",
                vendor_reference="FOREIGN-PROJECT-001",
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()


def test_database_rejects_expenditure_with_foreign_organization_expense_account(client):
    from app.database import SessionLocal
    from app.models import Expenditure

    org, project, cash, expense = setup(client)

    other_org = client.post(
        "/organizations",
        json={"name": "Foreign Expense Account Organization"},
    ).json()

    other_expense = client.post(
        "/accounts",
        json={
            "organization_id": other_org["id"],
            "code": "FOREIGN-EXP",
            "name": "Foreign Expense",
            "account_type": "expense",
        },
    ).json()

    with SessionLocal() as db:
        db.add(
            Expenditure(
                organization_id=org["id"],
                project_id=project["id"],
                expense_account_id=other_expense["id"],
                cash_account_id=cash["id"],
                amount_minor=10000,
                category="Integrity test",
                vendor_reference="FOREIGN-EXPENSE-001",
            )
        )

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

def test_password_hashing_and_verification():
    password = "TestPassword123!"

    password_hash = hash_password(password)

    assert password_hash != password
    assert password_hash.startswith("$argon2id$")
    assert verify_password(password, password_hash) is True
    assert verify_password("WrongPassword!", password_hash) is False


@pytest.fixture()
def auth_context(client):
    """Exercise reusable auth dependencies against the isolated test DB."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    import app.auth as auth
    import app.database as database
    from app.models import Organization, OrganizationMembership, User

    auth_app = FastAPI()

    @auth_app.get("/test/current-user")
    def current_user_route(current_user=Depends(auth.get_current_user)):
        return {"id": current_user.id, "email": current_user.email}

    @auth_app.get("/test/membership")
    def membership_route(
        membership=Depends(auth.get_organization_membership),
    ):
        return {
            "organization_id": membership.organization_id,
            "role": membership.role,
        }

    role_dependencies = {
        "owner": auth.require_owner,
        "admin": auth.require_admin,
        "finance": auth.require_finance,
        "viewer": auth.require_viewer,
    }
    for role_name, dependency in role_dependencies.items():
        def role_route(membership=Depends(dependency)):
            return {"role": membership.role}

        auth_app.add_api_route(
            f"/test/roles/{role_name}", role_route, methods=["GET"]
        )

    def create_identity(role="viewer", active=True):
        db = database.SessionLocal()
        try:
            user = User(
                email="pending@example.test",
                password_hash="unused-in-auth-tests",
                full_name="Auth Test User",
                is_active=active,
            )
            organization = Organization(name="Pending organization")
            db.add_all([user, organization])
            db.flush()
            user.email = f"user-{user.id}@example.test"
            organization.name = f"Organization {organization.id}"
            if role is not None:
                db.add(
                    OrganizationMembership(
                        user_id=user.id,
                        organization_id=organization.id,
                        role=role,
                    )
                )
            db.commit()
            return user.id, organization.id
        finally:
            db.close()

    with TestClient(auth_app) as test_client:
        yield test_client, create_identity, auth


def test_missing_authorization_header_returns_401(auth_context):
    auth_client, _, _ = auth_context

    response = auth_client.get("/test/current-user")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_malformed_token_returns_401(auth_context):
    auth_client, _, _ = auth_context

    response = auth_client.get(
        "/test/current-user",
        headers={"Authorization": "Bearer not-a-valid-jwt"},
    )

    assert response.status_code == 401


def test_invalid_jwt_signature_returns_401(auth_context):
    from datetime import datetime, timedelta, timezone

    import jwt

    auth_client, _, _ = auth_context
    token = jwt.encode(
        {
            "sub": "1",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        "a-different-test-signing-key-with-more-than-32-bytes",
        algorithm="HS256",
    )

    response = auth_client.get(
        "/test/current-user",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


def test_expired_token_returns_401(auth_context):
    from datetime import datetime, timedelta, timezone

    import jwt

    auth_client, _, _ = auth_context
    expired = jwt.encode(
        {
            "sub": "1",
            "iat": datetime.now(timezone.utc) - timedelta(minutes=2),
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        },
        "impactledger-tests-jwt-secret-key-2026",
        algorithm="HS256",
    )

    response = auth_client.get(
        "/test/current-user",
        headers={"Authorization": f"Bearer {expired}"},
    )

    assert response.status_code == 401


def test_valid_token_resolves_user_from_sub(auth_context):
    auth_client, create_identity, auth = auth_context
    user_id, _ = create_identity(role=None)

    response = auth_client.get(
        "/test/current-user",
        headers={"Authorization": f"Bearer {auth.create_access_token(user_id)}"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": user_id,
        "email": f"user-{user_id}@example.test",
    }


def test_inactive_user_returns_401(auth_context):
    auth_client, create_identity, auth = auth_context
    user_id, _ = create_identity(role=None, active=False)

    response = auth_client.get(
        "/test/current-user",
        headers={"Authorization": f"Bearer {auth.create_access_token(user_id)}"},
    )

    assert response.status_code == 401


def test_authenticated_nonmember_returns_403(auth_context):
    auth_client, create_identity, auth = auth_context
    user_id, organization_id = create_identity(role=None)

    response = auth_client.get(
        f"/test/membership?organization_id={organization_id}",
        headers={"Authorization": f"Bearer {auth.create_access_token(user_id)}"},
    )

    assert response.status_code == 403


def test_member_dependency_returns_membership_role(auth_context):
    auth_client, create_identity, auth = auth_context
    user_id, organization_id = create_identity(role="finance")

    response = auth_client.get(
        f"/test/membership?organization_id={organization_id}",
        headers={"Authorization": f"Bearer {auth.create_access_token(user_id)}"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "organization_id": organization_id,
        "role": "finance",
    }


def test_role_dependencies_enforce_permissions(auth_context):
    auth_client, create_identity, auth = auth_context
    expected_statuses = {
        "owner": {"owner": 200, "admin": 200, "finance": 200, "viewer": 200},
        "admin": {"owner": 403, "admin": 200, "finance": 403, "viewer": 200},
        "finance": {"owner": 403, "admin": 403, "finance": 200, "viewer": 200},
        "viewer": {"owner": 403, "admin": 403, "finance": 403, "viewer": 200},
    }

    for member_role, route_statuses in expected_statuses.items():
        user_id, organization_id = create_identity(role=member_role)
        headers = {
            "Authorization": f"Bearer {auth.create_access_token(user_id)}"
        }
        for route_role, expected_status in route_statuses.items():
            response = auth_client.get(
                f"/test/roles/{route_role}?organization_id={organization_id}",
                headers=headers,
            )
            assert response.status_code == expected_status, (
                f"{member_role} on {route_role}: {response.text}"
            )


@pytest.fixture()
def member_headers(client):
    import itertools

    import app.auth as auth
    import app.database as database
    from app.models import OrganizationMembership, User

    sequence = itertools.count()

    def create_member(organization_id, role):
        with database.SessionLocal() as db:
            user = User(
                email=f"member-{next(sequence)}@example.test",
                password_hash="unused-in-api-tests",
                full_name=f"{role.title()} Test User",
                is_active=True,
            )
            db.add(user)
            db.flush()
            db.add(
                OrganizationMembership(
                    user_id=user.id,
                    organization_id=organization_id,
                    role=role,
                )
            )
            db.commit()
            user_id = user.id

        return {
            "Authorization": f"Bearer {auth.create_access_token(user_id)}"
        }

    return create_member


def test_financial_routes_require_authentication(client):
    for path in ("/auth/me", "/organizations", "/projects", "/allocations", "/expenditures"):
        response = client.get(path, headers={"Authorization": ""})
        assert response.status_code == 401, path

    response = client.post(
        "/organizations",
        json={"name": "Unauthenticated Organization"},
        headers={"Authorization": ""},
    )

    assert response.status_code == 401


def test_viewer_cannot_mutate_financial_or_administrative_data(
    client, member_headers
):
    org, project, cash, expense = setup(client)
    headers = member_headers(org["id"], "viewer")

    attempts = [
        client.post(
            "/projects",
            json={
                "organization_id": org["id"],
                "name": "Viewer Project",
                "budget_minor": 10000,
            },
            headers=headers,
        ),
        client.post(
            "/accounts",
            json={
                "organization_id": org["id"],
                "code": "VIEWER-1",
                "name": "Viewer Account",
                "account_type": "asset",
            },
            headers=headers,
        ),
        client.post(
            "/journal-entries",
            json={
                "organization_id": org["id"],
                "reference": "VIEWER-JOURNAL",
                "description": "Viewer cannot post",
                "lines": [
                    {"account_id": cash["id"], "debit_minor": 100},
                    {"account_id": cash["id"], "credit_minor": 100},
                ],
            },
            headers=headers,
        ),
        client.post(
            "/allocations",
            json={
                "organization_id": org["id"],
                "project_id": project["id"],
                "source_account_id": cash["id"],
                "amount_minor": 100,
            },
            headers=headers,
        ),
        client.post(
            "/expenditures",
            json={
                "organization_id": org["id"],
                "project_id": project["id"],
                "expense_account_id": expense["id"],
                "cash_account_id": cash["id"],
                "amount_minor": 100,
                "category": "Viewer attempt",
            },
            headers=headers,
        ),
    ]

    assert [response.status_code for response in attempts] == [403] * 5


def test_finance_can_perform_financial_mutations(client, member_headers):
    org, project, cash, expense = setup(client)
    headers = member_headers(org["id"], "finance")

    account = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "FIN-1",
            "name": "Finance Created Account",
            "account_type": "expense",
        },
        headers=headers,
    )
    journal = client.post(
        "/journal-entries",
        json={
            "organization_id": org["id"],
            "reference": "FINANCE-JOURNAL",
            "description": "Finance posted journal",
            "lines": [
                {"account_id": cash["id"], "debit_minor": 100},
                {"account_id": cash["id"], "credit_minor": 100},
            ],
        },
        headers=headers,
    )
    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 10000,
        },
        headers=headers,
    )
    expenditure = client.post(
        "/expenditures",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "expense_account_id": expense["id"],
            "cash_account_id": cash["id"],
            "amount_minor": 5000,
            "category": "Finance expenditure",
        },
        headers=headers,
    )

    assert account.status_code == 201, account.text
    assert journal.status_code == 201, journal.text
    assert allocation.status_code == 201, allocation.text
    assert expenditure.status_code == 201, expenditure.text


def test_admin_can_manage_projects_accounts_and_audit_logs(
    client, member_headers
):
    org, _, _, _ = setup(client)
    headers = member_headers(org["id"], "admin")

    project = client.post(
        "/projects",
        json={
            "organization_id": org["id"],
            "name": "Admin Project",
            "budget_minor": 10000,
        },
        headers=headers,
    )
    account = client.post(
        "/accounts",
        json={
            "organization_id": org["id"],
            "code": "ADMIN-1",
            "name": "Admin Account",
            "account_type": "asset",
        },
        headers=headers,
    )
    logs = client.get(
        f"/audit-logs?organization_id={org['id']}",
        headers=headers,
    )

    assert project.status_code == 201, project.text
    assert account.status_code == 201, account.text
    assert logs.status_code == 200, logs.text


def test_owner_has_full_organization_access(client):
    org, project, cash, _ = setup(client)

    logs = client.get(f"/audit-logs?organization_id={org['id']}")
    allocation = client.post(
        "/allocations",
        json={
            "organization_id": org["id"],
            "project_id": project["id"],
            "source_account_id": cash["id"],
            "amount_minor": 10000,
        },
    )

    assert logs.status_code == 200, logs.text
    assert allocation.status_code == 201, allocation.text


def test_organization_creation_adds_owner_membership(client):
    import app.database as database
    from app.models import OrganizationMembership, User

    response = client.post(
        "/organizations",
        json={"name": "Owner Membership Organization", "owner_id": 99999},
    )
    assert response.status_code == 201, response.text
    organization_id = response.json()["id"]

    with database.SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == "default-test-user@example.test")
        )
        membership = db.scalar(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == organization_id
            )
        )

    assert membership is not None
    assert membership.user_id == user.id
    assert membership.role == "owner"


def test_organization_data_is_scoped_to_membership(client, member_headers):
    org, project, cash, expense = setup(client)
    other_org = client.post(
        "/organizations",
        json={"name": "Other Tenant Organization"},
    ).json()
    other_project = client.post(
        "/projects",
        json={
            "organization_id": other_org["id"],
            "name": "Other Tenant Project",
            "budget_minor": 10000,
        },
    ).json()
    outsider_headers = member_headers(org["id"], "admin")

    for path in (
        "/projects",
        "/accounts",
        "/journal-entries",
        "/allocations",
        "/expenditures",
        "/transparency/projects",
        "/audit-logs",
    ):
        response = client.get(path, headers=outsider_headers)
        assert response.status_code == 200, response.text
        if path == "/transparency/projects":
            assert all(
                item["project_id"] != other_project["id"]
                for item in response.json()
            )
        else:
            assert all(
                item.get("organization_id") != other_org["id"]
                for item in response.json()
            )

    cross_org_gets = [
        client.get(
            f"{path}?organization_id={other_org['id']}",
            headers=outsider_headers,
        )
        for path in (
            "/projects",
            "/accounts",
            "/journal-entries",
            "/allocations",
            "/expenditures",
            "/transparency/projects",
            "/audit-logs",
        )
    ]
    assert [response.status_code for response in cross_org_gets] == [403] * 7

    cross_org_posts = [
        client.post(
            "/projects",
            json={
                "organization_id": other_org["id"],
                "name": "Unauthorized Project",
                "budget_minor": 100,
            },
            headers=outsider_headers,
        ),
        client.post(
            "/accounts",
            json={
                "organization_id": other_org["id"],
                "code": "OTHER-1",
                "name": "Unauthorized Account",
                "account_type": "asset",
            },
            headers=outsider_headers,
        ),
        client.post(
            "/journal-entries",
            json={
                "organization_id": other_org["id"],
                "reference": "UNAUTHORIZED-JOURNAL",
                "description": "Should be denied before processing",
                "lines": [
                    {"account_id": cash["id"], "debit_minor": 10},
                    {"account_id": cash["id"], "credit_minor": 10},
                ],
            },
            headers=outsider_headers,
        ),
        client.post(
            "/allocations",
            json={
                "organization_id": other_org["id"],
                "project_id": other_project["id"],
                "source_account_id": cash["id"],
                "amount_minor": 10,
            },
            headers=outsider_headers,
        ),
        client.post(
            "/expenditures",
            json={
                "organization_id": other_org["id"],
                "project_id": other_project["id"],
                "expense_account_id": expense["id"],
                "cash_account_id": cash["id"],
                "amount_minor": 10,
                "category": "Cross tenant attempt",
            },
            headers=outsider_headers,
        ),
    ]
    assert [response.status_code for response in cross_org_posts] == [403] * 5
