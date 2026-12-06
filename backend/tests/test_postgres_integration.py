"""High-risk database/API checks against an isolated PostgreSQL schema.

Set POSTGRES_TEST_DATABASE_URL (recommended) or DATABASE_URL to a PostgreSQL
database where the test role can create and drop schemas. Each run creates a
uniquely named schema and drops it at teardown.
"""

import importlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError


pytestmark = pytest.mark.postgresql

BACKEND_DIR = Path(__file__).resolve().parents[1]
JWT_SECRET = "impactledger-postgresql-integration-test-secret"


@pytest.fixture(scope="session")
def pg_app():
    configured_url = (
        os.getenv("POSTGRES_TEST_DATABASE_URL")
        or os.getenv("DATABASE_URL")
    )
    if not configured_url:
        pytest.skip(
            "PostgreSQL integration tests require POSTGRES_TEST_DATABASE_URL "
            "or DATABASE_URL"
        )

    from app.database import normalize_database_url

    base_url = make_url(normalize_database_url(configured_url))
    if base_url.get_backend_name() != "postgresql":
        pytest.skip("PostgreSQL integration tests require a PostgreSQL URL")

    schema = f"impactledger_test_{uuid4().hex}"
    schema_url = base_url.update_query_dict(
        {"options": f"-csearch_path={schema}"}
    )

    from sqlalchemy import create_engine

    admin_engine = create_engine(base_url, pool_pre_ping=True)
    with admin_engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')

    original_database_url = os.environ.get("DATABASE_URL")
    original_jwt_secret = os.environ.get("JWT_SECRET_KEY")
    os.environ["DATABASE_URL"] = str(schema_url)
    os.environ["JWT_SECRET_KEY"] = JWT_SECRET

    try:
        import app.database as database
        import app.models as models

        database = importlib.reload(database)
        models = importlib.reload(models)

        alembic_config = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_config.set_main_option(
            "script_location", str(BACKEND_DIR / "migrations")
        )
        with database.engine.connect() as connection:
            alembic_config.attributes["connection"] = connection
            command.current(alembic_config)
            command.upgrade(alembic_config, "head")
            command.current(alembic_config)
            command.check(alembic_config)
            alembic_config.attributes.pop("connection", None)

        import app.auth as auth
        import app.main as main

        auth = importlib.reload(auth)
        main = importlib.reload(main)

        yield SimpleNamespace(
            database=database,
            models=models,
            main=main,
            engine=database.engine,
            schema=schema,
        )
    finally:
        if "database" in locals():
            database.engine.dispose()
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin_engine.dispose()
        if original_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_database_url
        if original_jwt_secret is None:
            os.environ.pop("JWT_SECRET_KEY", None)
        else:
            os.environ["JWT_SECRET_KEY"] = original_jwt_secret


@pytest.fixture()
def client(pg_app):
    tables = ", ".join(
        f'"{table.name}"'
        for table in reversed(pg_app.models.Base.metadata.sorted_tables)
    )
    with pg_app.engine.begin() as connection:
        connection.exec_driver_sql(
            f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"
        )

    user = pg_app.models.User(
        email="pg-owner@example.test",
        password_hash="unused-in-api-tests",
        full_name="PostgreSQL Test Owner",
        is_active=True,
    )
    with pg_app.database.SessionLocal() as db:
        db.add(user)
        db.commit()
        db.refresh(user)
        token = pg_app.main.create_access_token(user.id)

    with TestClient(
        pg_app.main.app,
        headers={"Authorization": f"Bearer {token}"},
    ) as test_client:
        yield test_client


def create_financial_fixture(client, budget_minor=500_000):
    response = client.post("/organizations", json={"name": "PG Test Org"})
    assert response.status_code == 201, response.text
    organization = response.json()

    response = client.post(
        "/projects",
        json={
            "organization_id": organization["id"],
            "name": "PG Project",
            "description": "PostgreSQL integration project",
            "budget_minor": budget_minor,
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()

    cash_response = client.post(
        "/accounts",
        json={
            "organization_id": organization["id"],
            "code": "1000",
            "name": "PG Cash",
            "account_type": "asset",
        },
    )
    assert cash_response.status_code == 201, cash_response.text
    cash = cash_response.json()

    revenue_response = client.post(
        "/accounts",
        json={
            "organization_id": organization["id"],
            "code": "4000",
            "name": "PG Contributions",
            "account_type": "revenue",
        },
    )
    assert revenue_response.status_code == 201, revenue_response.text
    revenue = revenue_response.json()

    expense_response = client.post(
        "/accounts",
        json={
            "organization_id": organization["id"],
            "code": "5000",
            "name": "PG Expense",
            "account_type": "expense",
            "project_id": project["id"],
        },
    )
    assert expense_response.status_code == 201, expense_response.text
    expense = expense_response.json()

    journal_response = client.post(
        "/journal-entries",
        json={
            "organization_id": organization["id"],
            "reference": "PG-DONATION-1",
            "description": "Initial contribution",
            "lines": [
                {
                    "account_id": cash["id"],
                    "debit_minor": 500_000,
                    "project_id": project["id"],
                },
                {
                    "account_id": revenue["id"],
                    "credit_minor": 500_000,
                    "project_id": project["id"],
                },
            ],
        },
    )
    assert journal_response.status_code == 201, journal_response.text

    return organization, project, cash, expense


def create_project(client, organization_id, name, budget_minor=500_000):
    response = client.post(
        "/projects",
        json={
            "organization_id": organization_id,
            "name": name,
            "budget_minor": budget_minor,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_expense_account(client, organization_id, code, project_id):
    response = client.post(
        "/accounts",
        json={
            "organization_id": organization_id,
            "code": code,
            "name": f"Expense {code}",
            "account_type": "expense",
            "project_id": project_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def allocate(client, organization_id, project_id, cash_id, amount_minor):
    return client.post(
        "/allocations",
        json={
            "organization_id": organization_id,
            "project_id": project_id,
            "source_account_id": cash_id,
            "amount_minor": amount_minor,
            "note": "PostgreSQL integration allocation",
        },
    )


def expenditure_payload(org, project, cash, expense, amount, category="PG spend"):
    return {
        "organization_id": org["id"],
        "project_id": project["id"],
        "expense_account_id": expense["id"],
        "cash_account_id": cash["id"],
        "amount_minor": amount,
        "category": category,
    }


def run_two_requests(client, barrier, request_factory):
    def worker(index):
        with TestClient(client.app, headers=client.headers) as worker_client:
            barrier.wait(timeout=15)
            return request_factory(worker_client, index)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker, index) for index in range(2)]
        return [future.result(timeout=45) for future in futures]


def test_postgresql_authentication_and_cross_tenant_isolation(client, pg_app):
    organization, _, cash, _ = create_financial_fixture(client)
    other_org_response = client.post(
        "/organizations", json={"name": "Other PG Tenant"}
    )
    assert other_org_response.status_code == 201, other_org_response.text
    other_org = other_org_response.json()

    outsider = pg_app.models.User(
        email="pg-outsider@example.test",
        password_hash="unused-in-api-tests",
        full_name="PG Outsider",
        is_active=True,
    )
    with pg_app.database.SessionLocal() as db:
        db.add(outsider)
        db.commit()
        db.refresh(outsider)
        token = pg_app.main.create_access_token(outsider.id)

    response = client.get(
        f"/projects?organization_id={organization['id']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403

    # The matching project and account IDs cannot be paired with a different
    # organization_id, even when application validation is bypassed.
    other_project = create_project(
        client, other_org["id"], "Other PG Project"
    )
    with pg_app.database.SessionLocal() as db:
        db.add(
            pg_app.models.Allocation(
                organization_id=organization["id"],
                project_id=other_project["id"],
                source_account_id=cash["id"],
                amount_minor=1,
                note="invalid tenant pairing",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_postgresql_schema_constraints_and_timestamps(client, pg_app):
    organization, project, cash, _ = create_financial_fixture(client)
    with pg_app.database.SessionLocal() as db:
        user = db.scalar(
            select(pg_app.models.User).where(
                pg_app.models.User.email == "pg-owner@example.test"
            )
        )
        membership = db.scalar(
            select(pg_app.models.OrganizationMembership).where(
                pg_app.models.OrganizationMembership.organization_id
                == organization["id"]
            )
        )
        assert membership.user_id == user.id
        assert membership.role == "owner"
        assert membership.created_at.tzinfo is not None
        assert membership.created_at.astimezone(timezone.utc).tzinfo is timezone.utc

        db.add(
            pg_app.models.OrganizationMembership(
                organization_id=organization["id"],
                user_id=user.id,
                role="invalid-role",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        db.add(
            pg_app.models.Allocation(
                organization_id=organization["id"],
                project_id=project["id"],
                source_account_id=cash["id"],
                amount_minor=0,
                note="invalid amount",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        entry = db.scalar(select(pg_app.models.JournalEntry))
        db.add(
            pg_app.models.JournalLine(
                organization_id=organization["id"],
                entry_id=entry.id,
                account_id=cash["id"],
                debit_minor=-1,
                credit_minor=0,
                memo="invalid negative journal line",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        db.add(
            pg_app.models.JournalLine(
                organization_id=organization["id"],
                entry_id=entry.id,
                account_id=cash["id"],
                debit_minor=0,
                credit_minor=0,
                memo="empty journal line",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        db.add(
            pg_app.models.OrganizationMembership(
                organization_id=organization["id"],
                user_id=user.id,
                role="owner",
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        with pytest.raises(IntegrityError):
            db.execute(
                insert(pg_app.models.User).values(
                    email=None,
                    password_hash="hash",
                    full_name="Missing email",
                    is_active=True,
                )
            )
        db.rollback()

        # Organization deletion is restricted while financial or membership
        # rows still reference it.
        with pytest.raises(IntegrityError):
            db.execute(
                delete(pg_app.models.Organization).where(
                    pg_app.models.Organization.id == organization["id"]
                )
            )
        db.rollback()

    inspector = __import__("sqlalchemy").inspect(pg_app.engine)
    journal_line_fks = inspector.get_foreign_keys("journal_lines")
    assert any(
        fk["constrained_columns"] == ["organization_id", "account_id"]
        for fk in journal_line_fks
    )
    assert "uq_expenditure_org_idempotency" in {
        index["name"] for index in inspector.get_indexes("expenditures")
    }


def test_postgresql_journal_balance_restricted_funds_and_budget(client):
    organization, project, cash, expense = create_financial_fixture(client)
    second_project = create_project(
        client, organization["id"], "PG Second Project"
    )
    second_expense = create_expense_account(
        client, organization["id"], "5010", second_project["id"]
    )

    unbalanced = client.post(
        "/journal-entries",
        json={
            "organization_id": organization["id"],
            "reference": "PG-UNBALANCED",
            "description": "Must be rejected",
            "lines": [
                {"account_id": cash["id"], "debit_minor": 100},
                {"account_id": expense["id"], "credit_minor": 99},
            ],
        },
    )
    assert unbalanced.status_code == 422

    restricted_response = client.post(
        "/accounts",
        json={
            "organization_id": organization["id"],
            "code": "1100",
            "name": "Restricted project cash",
            "account_type": "asset",
            "restricted": True,
            "project_id": project["id"],
        },
    )
    assert restricted_response.status_code == 201, restricted_response.text
    restricted_cash = restricted_response.json()
    wrong_project_allocation = allocate(
        client,
        organization["id"],
        second_project["id"],
        restricted_cash["id"],
        100,
    )
    assert wrong_project_allocation.status_code == 422
    wrong_project_expenditure = client.post(
        "/expenditures",
        json=expenditure_payload(
            organization,
            second_project,
            restricted_cash,
            second_expense,
            1,
        ),
    )
    assert wrong_project_expenditure.status_code == 422

    first_allocation = allocate(
        client, organization["id"], project["id"], cash["id"], 300_000
    )
    assert first_allocation.status_code == 201, first_allocation.text
    over_budget = allocate(
        client, organization["id"], project["id"], cash["id"], 200_001
    )
    assert over_budget.status_code == 422


def test_postgresql_expenditure_rollback_and_audit_atomicity(
    client, pg_app, monkeypatch
):
    org, project, cash, expense = create_financial_fixture(client)
    assert allocate(client, org["id"], project["id"], cash["id"], 100_000).status_code == 201

    def counts():
        with pg_app.database.SessionLocal() as db:
            return tuple(
                db.query(model).count()
                for model in (
                    pg_app.models.Expenditure,
                    pg_app.models.JournalEntry,
                    pg_app.models.JournalLine,
                    pg_app.models.AuditLog,
                )
            )

    before = counts()

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("simulated PostgreSQL audit failure")

    monkeypatch.setattr(pg_app.main, "audit", fail_audit)
    with pytest.raises(RuntimeError, match="simulated PostgreSQL audit failure"):
        client.post(
            "/expenditures",
            json=expenditure_payload(org, project, cash, expense, 10_000),
        )
    assert counts() == before

    monkeypatch.undo()
    response = client.post(
        "/expenditures",
        json=expenditure_payload(org, project, cash, expense, 10_000),
    )
    assert response.status_code == 201, response.text
    with pg_app.database.SessionLocal() as db:
        audit_row = db.scalar(
            select(pg_app.models.AuditLog).where(
                pg_app.models.AuditLog.action == "expenditure.recorded"
            )
        )
        expenditure_row = db.get(
            pg_app.models.Expenditure, response.json()["id"]
        )
        assert audit_row is not None
        assert audit_row.entity_id == str(expenditure_row.id)
        assert expenditure_row.journal_entry_id == response.json()["journal_entry_id"]


def test_postgresql_idempotency_is_stable_and_conflicts_are_rejected(
    client, pg_app
):
    org, project, cash, expense = create_financial_fixture(client)
    assert allocate(client, org["id"], project["id"], cash["id"], 100_000).status_code == 201
    payload = expenditure_payload(org, project, cash, expense, 25_000)
    headers = {"Idempotency-Key": "pg-request-123"}

    first = client.post("/expenditures", json=payload, headers=headers)
    replay = client.post("/expenditures", json=payload, headers=headers)
    conflict = client.post(
        "/expenditures",
        json={**payload, "amount_minor": 30_000},
        headers=headers,
    )

    assert first.status_code == 201, first.text
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert conflict.status_code == 409
    with pg_app.database.SessionLocal() as db:
        assert db.query(pg_app.models.Expenditure).count() == 1


def test_postgresql_concurrent_expenditures_serialize_on_project(client, pg_app):
    org, project, cash, expense = create_financial_fixture(client)
    assert allocate(client, org["id"], project["id"], cash["id"], 100_000).status_code == 201
    barrier = Barrier(2)

    responses = run_two_requests(
        client,
        barrier,
        lambda worker, index: worker.post(
            "/expenditures",
            json=expenditure_payload(
                org, project, cash, expense, 70_000, f"Concurrent {index}"
            ),
        ),
    )
    assert sorted(response.status_code for response in responses) == [201, 422]
    with pg_app.database.SessionLocal() as db:
        assert db.query(pg_app.models.Expenditure).count() == 1


def test_postgresql_concurrent_allocations_respect_project_budget(client):
    org, project, cash, _ = create_financial_fixture(client)
    barrier = Barrier(2)
    responses = run_two_requests(
        client,
        barrier,
        lambda worker, _index: allocate(
            worker, org["id"], project["id"], cash["id"], 300_000
        ),
    )
    assert sorted(response.status_code for response in responses) == [201, 422]


def test_postgresql_projects_share_unrestricted_cash_safely(client, pg_app):
    org, project_a, cash, expense_a = create_financial_fixture(client)
    project_b = create_project(client, org["id"], "PG Shared Cash Project")
    expense_b = create_expense_account(
        client, org["id"], "5010", project_b["id"]
    )

    assert allocate(client, org["id"], project_a["id"], cash["id"], 250_000).status_code == 201
    assert allocate(client, org["id"], project_b["id"], cash["id"], 250_000).status_code == 201

    barrier = Barrier(2)
    responses = run_two_requests(
        client,
        barrier,
        lambda worker, index: worker.post(
            "/expenditures",
            json=expenditure_payload(
                org,
                project_a if index == 0 else project_b,
                cash,
                expense_a if index == 0 else expense_b,
                250_000,
                f"Shared cash {index}",
            ),
        ),
    )
    assert [response.status_code for response in responses] == [201, 201], [
        (response.status_code, response.text) for response in responses
    ]
    with pg_app.database.SessionLocal() as db:
        cash_row = db.get(pg_app.models.Account, cash["id"])
        assert pg_app.main.balance(db, cash_row) == 0
        assert db.query(pg_app.models.Expenditure).count() == 2


def test_postgresql_journal_and_expenditure_use_consistent_account_lock_order(
    client,
):
    organization_response = client.post(
        "/organizations", json={"name": "PG Lock Ordering Org"}
    )
    assert organization_response.status_code == 201
    organization = organization_response.json()
    project = create_project(
        client, organization["id"], "PG Lock Ordering Project"
    )

    # Create the expense account first so its ID sorts before the cash ID.
    expense = create_expense_account(
        client, organization["id"], "5000", project["id"]
    )
    cash_response = client.post(
        "/accounts",
        json={
            "organization_id": organization["id"],
            "code": "1000",
            "name": "PG Lock Ordering Cash",
            "account_type": "asset",
        },
    )
    assert cash_response.status_code == 201, cash_response.text
    cash = cash_response.json()
    revenue_response = client.post(
        "/accounts",
        json={
            "organization_id": organization["id"],
            "code": "4000",
            "name": "PG Lock Ordering Revenue",
            "account_type": "revenue",
        },
    )
    assert revenue_response.status_code == 201, revenue_response.text
    revenue = revenue_response.json()

    donation = client.post(
        "/journal-entries",
        json={
            "organization_id": organization["id"],
            "reference": "PG-LOCK-DONATION",
            "description": "Fund lock-order test",
            "lines": [
                {"account_id": cash["id"], "debit_minor": 100_000},
                {"account_id": revenue["id"], "credit_minor": 100_000},
            ],
        },
    )
    assert donation.status_code == 201, donation.text
    assert allocate(
        client, organization["id"], project["id"], cash["id"], 100_000
    ).status_code == 201

    barrier = Barrier(2)

    def concurrent_operation(worker, index):
        if index == 0:
            return worker.post(
                "/expenditures",
                json=expenditure_payload(
                    organization, project, cash, expense, 50_000
                ),
            )
        return worker.post(
            "/journal-entries",
            json={
                "organization_id": organization["id"],
                "reference": "PG-LOCK-CONCURRENT-JOURNAL",
                "description": "Concurrent account lock",
                "lines": [
                    {
                        "account_id": cash["id"],
                        "debit_minor": 10_000,
                        "project_id": project["id"],
                    },
                    {
                        "account_id": expense["id"],
                        "credit_minor": 10_000,
                        "project_id": project["id"],
                    },
                ],
            },
        )

    responses = run_two_requests(client, barrier, concurrent_operation)
    assert [response.status_code for response in responses] == [201, 201], [
        (response.status_code, response.text) for response in responses
    ]


def test_postgresql_concurrent_idempotency_key_creates_one_expenditure(
    client, pg_app
):
    org, project, cash, expense = create_financial_fixture(client)
    assert allocate(client, org["id"], project["id"], cash["id"], 100_000).status_code == 201
    payload = expenditure_payload(org, project, cash, expense, 25_000)
    barrier = Barrier(2)

    responses = run_two_requests(
        client,
        barrier,
        lambda worker, _index: worker.post(
            "/expenditures",
            json=payload,
            headers={"Idempotency-Key": "pg-concurrent-key"},
        ),
    )
    assert [response.status_code for response in responses] == [201, 201], [
        (response.status_code, response.text) for response in responses
    ]
    assert responses[0].json()["id"] == responses[1].json()["id"]
    with pg_app.database.SessionLocal() as db:
        assert db.query(pg_app.models.Expenditure).count() == 1
