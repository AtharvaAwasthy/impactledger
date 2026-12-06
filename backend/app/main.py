
import json
import logging

from fastapi import FastAPI, Depends, HTTPException, Header, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.config import load_settings
from app.database import engine, get_db
from app.models import (
    Organization, Project, Account, JournalEntry, JournalLine,
    Allocation, Expenditure, AuditLog, User, OrganizationMembership
)
from app.auth import (
    create_access_token,
    ensure_membership_role,
    get_current_user,
    load_organization_membership,
)
from app.security import hash_password, verify_password

settings = load_settings()
logger = logging.getLogger("impactledger")
app = FastAPI(title="ImpactLedger API", version="0.1.0", debug=False)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_allowed_origins),
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    allow_credentials=False,
)


@app.exception_handler(RequestValidationError)
async def request_validation_error_handler(
    _request: Request,
    exc: RequestValidationError,
):
    # Pydantic's default response includes the rejected input value. Omit it so
    # passwords and other request fields cannot be reflected to API clients.
    errors = [
        {
            "loc": error.get("loc", ()),
            "msg": error.get("msg", "Invalid value"),
            "type": error.get("type", "value_error"),
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(Exception)
async def internal_error_handler(request: Request, _exc: Exception):
    # Never log exception text, which can contain SQL parameters or URLs with
    # credentials. Method, path, and exception class are enough to correlate
    # with deployment-level traces without recording request data.
    logger.error(
        "Unhandled API exception method=%s path=%s exception_type=%s",
        request.method,
        request.url.path,
        type(_exc).__name__,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)

class AuthRegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)


class AuthLoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AuthenticatedUserOut(BaseModel):
    id: int
    email: str
    full_name: str


class ProjectIn(BaseModel):
    organization_id: int
    name: str = Field(min_length=2, max_length=160)
    description: str = ""
    budget_minor: int = Field(ge=0)


class AccountIn(BaseModel):
    organization_id: int
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    account_type: str = Field(min_length=1, max_length=24)
    restricted: bool = False
    project_id: int | None = None


class LineIn(BaseModel):
    account_id: int
    debit_minor: int = Field(default=0, ge=0)
    credit_minor: int = Field(default=0, ge=0)
    project_id: int | None = None
    memo: str = Field(default="", max_length=200)


class JournalIn(BaseModel):
    organization_id: int
    reference: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=300)
    lines: list[LineIn] = Field(min_length=2)


class AllocationIn(BaseModel):
    organization_id: int
    project_id: int
    source_account_id: int
    amount_minor: int = Field(gt=0)
    note: str = Field(default="", max_length=250)


class ExpenditureIn(BaseModel):
    organization_id: int
    project_id: int
    expense_account_id: int
    cash_account_id: int
    amount_minor: int = Field(gt=0)
    category: str = Field(min_length=1, max_length=120)
    vendor_reference: str = Field(default="", max_length=120)

def normalize_email(email: str) -> str:
    return email.strip().lower()


@app.post("/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(data: AuthRegisterIn, db: Session = Depends(get_db)):
    email = normalize_email(data.email)

    existing = db.execute(
        select(User).where(User.email == email)
    ).scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    user = User(
        email=email,
        password_hash=hash_password(data.password),
        full_name=data.full_name.strip(),
        is_active=True,
    )

    db.add(user)

    try:
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    return TokenOut(
        access_token=create_access_token(user.id),
        token_type="bearer",
    )

@app.post("/auth/login", response_model=TokenOut)
def login(data: AuthLoginIn, db: Session = Depends(get_db)):
    email = normalize_email(data.email)

    user = db.execute(
        select(User).where(User.email == email)
    ).scalar_one_or_none()

    if (
        user is None
        or not user.is_active
        or not verify_password(data.password, user.password_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenOut(
        access_token=create_access_token(user.id),
        token_type="bearer",
    )


@app.get("/auth/me", response_model=AuthenticatedUserOut)
def current_user_profile(current_user: User = Depends(get_current_user)):
    return AuthenticatedUserOut(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
    )

def audit(db, org_id, action, kind, entity_id, details, *, actor_user_id: int):
    db.add(
        AuditLog(
            organization_id=org_id,
            actor=f"user:{actor_user_id}",
            action=action,
            entity_type=kind,
            entity_id=str(entity_id),
            details=json.dumps(details, sort_keys=True)
        )
    )


def balance(db, account):
    rows = db.execute(
        select(
            func.coalesce(func.sum(JournalLine.debit_minor), 0),
            func.coalesce(func.sum(JournalLine.credit_minor), 0)
        ).where(JournalLine.account_id == account.id)
    ).one()

    debit, credit = int(rows[0]), int(rows[1])

    return (
        debit - credit
        if account.account_type in ("asset", "expense")
        else credit - debit
    )


def lock_row(db, model, row_id):
    """Serialize related financial writes using native row locks on PostgreSQL."""
    if db.get_bind().dialect.name == "sqlite":
        # A no-op UPDATE obtains SQLite's database write lock, since SQLite
        # does not implement SELECT ... FOR UPDATE.
        db.execute(
            model.__table__.update()
            .where(model.id == row_id)
            .values(id=model.id)
        )
    else:
        db.execute(
            select(model.id)
            .where(model.id == row_id)
            .with_for_update()
        )


def authorize_organization(db, current_user, organization_id, allowed_roles=None):
    membership = load_organization_membership(
        db, current_user, organization_id
    )
    if allowed_roles:
        ensure_membership_role(membership, *allowed_roles)
    return membership


def authorized_organization_ids(
    db,
    current_user,
    organization_id=None,
    allowed_roles=None,
):
    if organization_id is not None:
        authorize_organization(
            db, current_user, organization_id, allowed_roles
        )
        return [organization_id]

    memberships = db.scalars(
        select(OrganizationMembership).where(
            OrganizationMembership.user_id == current_user.id
        )
    ).all()
    if allowed_roles:
        allowed_roles = set(allowed_roles)
        memberships = [m for m in memberships if m.role in allowed_roles]
    return [membership.organization_id for membership in memberships]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def readiness():
    """Check database availability without exposing connection details."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning(
            "Database readiness check failed exception_type=%s",
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready"},
        )
    return {"status": "ready"}


@app.post("/organizations", status_code=201)
def create_org(
    payload: OrgIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if db.scalar(
        select(Organization.id).where(Organization.name == payload.name)
    ):
        raise HTTPException(409, "Organization already exists")

    obj = Organization(name=payload.name)
    db.add(obj)
    db.flush()

    db.add(
        OrganizationMembership(
            organization_id=obj.id,
            user_id=current_user.id,
            role="owner",
        )
    )

    audit(
        db, obj.id, "organization.created",
        "organization", obj.id, {"name": obj.name},
        actor_user_id=current_user.id,
    )

    db.commit()
    db.refresh(obj)

    return {"id": obj.id, "name": obj.name}


@app.get("/organizations")
def list_organizations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.execute(
        select(Organization, OrganizationMembership.role)
        .join(
            OrganizationMembership,
            OrganizationMembership.organization_id == Organization.id,
        )
        .where(OrganizationMembership.user_id == current_user.id)
        .order_by(Organization.name, Organization.id)
    ).all()
    return [
        {"id": organization.id, "name": organization.name, "role": role}
        for organization, role in rows
    ]


@app.post("/projects", status_code=201)
def create_project(
    payload: ProjectIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_organization(
        db, current_user, payload.organization_id, ("owner", "admin")
    )

    if not db.get(Organization, payload.organization_id):
        raise HTTPException(404, "Organization not found")

    obj = Project(**payload.model_dump())
    db.add(obj)
    db.flush()

    audit(
        db, obj.organization_id, "project.created",
        "project", obj.id, {"name": obj.name},
        actor_user_id=current_user.id,
    )

    db.commit()
    db.refresh(obj)

    return {
        "id": obj.id,
        "organization_id": obj.organization_id,
        "name": obj.name,
        "description": obj.description,
        "budget_minor": obj.budget_minor,
        "active": obj.active
    }


@app.get("/projects")
def list_projects(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db, current_user, organization_id
    )
    return [
        {
            "id": p.id,
            "organization_id": p.organization_id,
            "name": p.name,
            "description": p.description,
            "budget_minor": p.budget_minor,
            "active": p.active
        }
        for p in db.scalars(
            select(Project)
            .where(Project.organization_id.in_(organization_ids))
            .order_by(Project.id)
        ).all()
    ]


@app.post("/accounts", status_code=201)
def create_account(
    payload: AccountIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_organization(
        db,
        current_user,
        payload.organization_id,
        ("owner", "admin", "finance"),
    )

    allowed = {"asset", "liability", "equity", "revenue", "expense"}

    if payload.account_type not in allowed:
        raise HTTPException(422, "Invalid account_type")

    if not db.get(Organization, payload.organization_id):
        raise HTTPException(404, "Organization not found")

    if payload.project_id is not None:
        project = db.get(Project, payload.project_id)

        if (
            not project
            or project.organization_id != payload.organization_id
        ):
            raise HTTPException(
                422,
                "Project must belong to the specified organization"
            )

    obj = Account(**payload.model_dump())
    db.add(obj)
    db.flush()

    audit(
        db, obj.organization_id, "account.created",
        "account", obj.id,
        {"code": obj.code, "name": obj.name},
        actor_user_id=current_user.id,
    )

    db.commit()
    db.refresh(obj)

    return {
        "id": obj.id,
        "code": obj.code,
        "name": obj.name,
        "account_type": obj.account_type,
        "restricted": obj.restricted
    }


@app.get("/accounts")
def list_accounts(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db, current_user, organization_id
    )
    return [
        {
            "id": a.id,
            "organization_id": a.organization_id,
            "code": a.code,
            "name": a.name,
            "account_type": a.account_type,
            "restricted": a.restricted,
            "project_id": a.project_id
        }
        for a in db.scalars(
            select(Account)
            .where(Account.organization_id.in_(organization_ids))
            .order_by(Account.id)
        ).all()
    ]


@app.post("/journal-entries", status_code=201)
def post_journal(
    payload: JournalIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_organization(
        db,
        current_user,
        payload.organization_id,
        ("owner", "admin", "finance"),
    )

    if not db.get(Organization, payload.organization_id):
        raise HTTPException(404, "Organization not found")

    if db.scalar(
        select(JournalEntry.id).where(
            JournalEntry.reference == payload.reference
        )
    ):
        raise HTTPException(409, "Journal reference already exists")

    debits = sum(x.debit_minor for x in payload.lines)
    credits = sum(x.credit_minor for x in payload.lines)

    if debits <= 0 or debits != credits:
        raise HTTPException(
            422,
            "Journal entry must have equal, positive total debits and credits"
        )

    # Financial writes lock referenced projects before accounts, then accounts
    # in ID order. This matches allocation/expenditure lock order and avoids
    # PostgreSQL deadlocks where an expenditure holds a project while journal
    # line foreign-key checks need that project after account locks are held.
    for project_id in sorted(
        {line.project_id for line in payload.lines if line.project_id is not None}
    ):
        lock_row(db, Project, project_id)

    for account_id in sorted({line.account_id for line in payload.lines}):
        lock_row(db, Account, account_id)

    for line in payload.lines:
        if (line.debit_minor > 0) == (line.credit_minor > 0):
            raise HTTPException(
                422,
                "Each line must contain exactly one positive debit or credit"
            )

        acct = db.get(Account, line.account_id)

        if (
            not acct
            or acct.organization_id != payload.organization_id
            or not acct.active
        ):
            raise HTTPException(
                422,
                f"Invalid account_id {line.account_id}"
            )

        if (
            acct.project_id is not None
            and line.project_id != acct.project_id
        ):
            raise HTTPException(
                422,
                f"Account {acct.id} is designated for project "
                f"{acct.project_id} and cannot be used for another project"
            )

        if line.project_id is not None:
            project = db.get(Project, line.project_id)

            if (
                not project
                or project.organization_id != payload.organization_id
            ):
                raise HTTPException(
                    422,
                    f"Invalid project_id {line.project_id} for this organization"
                )

    entry = JournalEntry(
        organization_id=payload.organization_id,
        reference=payload.reference,
        description=payload.description,
        status="posted"
    )

    entry.lines = [
        JournalLine(
            organization_id=payload.organization_id,
            account_id=x.account_id,
            debit_minor=x.debit_minor,
            credit_minor=x.credit_minor,
            project_id=x.project_id,
            memo=x.memo
        )
        for x in payload.lines
    ]

    db.add(entry)
    db.flush()

    audit(
        db, payload.organization_id, "journal.posted",
        "journal_entry", entry.id,
        {
            "reference": entry.reference,
            "debits_minor": debits,
            "credits_minor": credits
        },
        actor_user_id=current_user.id,
    )

    db.commit()
    db.refresh(entry)

    return {
        "id": entry.id,
        "reference": entry.reference,
        "description": entry.description,
        "status": entry.status
    }


@app.get("/journal-entries")
def journals(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db, current_user, organization_id
    )
    entries = db.scalars(
        select(JournalEntry)
        .where(JournalEntry.organization_id.in_(organization_ids))
        .order_by(JournalEntry.id.desc())
    ).all()

    return [
        {
            "id": e.id,
            "organization_id": e.organization_id,
            "reference": e.reference,
            "description": e.description,
            "status": e.status,
            "created_at": e.created_at.isoformat(),
            "lines": [
                {
                    "account_id": l.account_id,
                    "debit_minor": l.debit_minor,
                    "credit_minor": l.credit_minor,
                    "project_id": l.project_id,
                    "memo": l.memo
                }
                for l in e.lines
            ]
        }
        for e in entries
    ]


@app.post("/allocations", status_code=201)
def allocate(
    payload: AllocationIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_organization(
        db,
        current_user,
        payload.organization_id,
        ("owner", "admin", "finance"),
    )

    # Acquire write locks before checking budget and cash availability.
    # This serializes concurrent allocations against the same project.
    lock_row(db, Project, payload.project_id)
    lock_row(db, Account, payload.source_account_id)

    project = db.get(Project, payload.project_id)
    acct = db.get(Account, payload.source_account_id)

    if not project or project.organization_id != payload.organization_id:
        raise HTTPException(404, "Project not found in organization")

    if (
        not acct
        or acct.organization_id != payload.organization_id
        or acct.account_type != "asset"
        or not acct.active
    ):
        raise HTTPException(
            422,
            "Source must be an active asset account in this organization"
        )

    # Enforce restricted-fund designation.
    if acct.restricted:
        if acct.project_id is None:
            raise HTTPException(
                422,
                "Restricted source account must be designated to a project"
            )

        if acct.project_id != project.id:
            raise HTTPException(
                422,
                "Restricted funds can only be allocated to their designated project"
            )

    # Check the project's remaining allocation budget.
    allocated = db.scalar(
        select(func.coalesce(func.sum(Allocation.amount_minor), 0)).where(
            Allocation.project_id == project.id
        )
    ) or 0

    remaining_budget = project.budget_minor - int(allocated)

    if payload.amount_minor > remaining_budget:
        raise HTTPException(
            422,
            "Allocation exceeds remaining project budget"
        )

    # Independently check available unallocated cash.
    cash_available = balance(db, acct)

    reserved = db.scalar(
        select(func.coalesce(func.sum(Allocation.amount_minor), 0)).where(
            Allocation.source_account_id == acct.id
        )
    ) or 0

    if payload.amount_minor > cash_available - int(reserved):
        raise HTTPException(
            422,
            "Allocation exceeds available unallocated cash"
        )

    obj = Allocation(
        organization_id=payload.organization_id,
        project_id=project.id,
        source_account_id=acct.id,
        amount_minor=payload.amount_minor,
        note=payload.note
    )

    db.add(obj)
    db.flush()

    audit(
        db,
        payload.organization_id,
        "funds.allocated",
        "allocation",
        obj.id,
        {
            "project_id": project.id,
            "amount_minor": payload.amount_minor,
            "source_account_id": acct.id
        },
        actor_user_id=current_user.id,
    )

    db.commit()
    db.refresh(obj)

    return {
        "id": obj.id,
        "project_id": obj.project_id,
        "amount_minor": obj.amount_minor,
        "note": obj.note
    }


@app.get("/allocations")
def list_allocations(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db, current_user, organization_id
    )
    rows = db.scalars(
        select(Allocation)
        .where(Allocation.organization_id.in_(organization_ids))
        .order_by(Allocation.id.desc())
        .limit(200)
    ).all()
    return [
        {
            "id": row.id,
            "organization_id": row.organization_id,
            "project_id": row.project_id,
            "source_account_id": row.source_account_id,
            "amount_minor": row.amount_minor,
            "note": row.note,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


@app.post("/expenditures", status_code=201)
def spend(
    payload: ExpenditureIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    )
):
    authorize_organization(
        db,
        current_user,
        payload.organization_id,
        ("owner", "admin", "finance"),
    )

    # Lock the project before its accounts, then lock both accounts in the
    # same ascending ID order used by journal posting. This protects cash and
    # avoids a PostgreSQL deadlock between an expenditure and a journal that
    # touches the expense and cash accounts in the opposite order.
    lock_row(db, Project, payload.project_id)
    for account_id in sorted(
        {payload.expense_account_id, payload.cash_account_id}
    ):
        lock_row(db, Account, account_id)
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()

        if not idempotency_key or len(idempotency_key) > 100:
            raise HTTPException(
                422,
                "Idempotency-Key must contain 1 to 100 characters"
            )

        existing = db.scalar(
            select(Expenditure).where(
                Expenditure.organization_id == payload.organization_id,
                Expenditure.idempotency_key == idempotency_key
            )
        )

        if existing:
            same_request = (
                existing.project_id == payload.project_id
                and existing.expense_account_id == payload.expense_account_id
                and existing.cash_account_id == payload.cash_account_id
                and existing.amount_minor == payload.amount_minor
                and existing.category == payload.category
                and existing.vendor_reference == payload.vendor_reference
            )

            if not same_request:
                raise HTTPException(
                    409,
                    "Idempotency key was already used with different expenditure details"
                )

            return {
                "id": existing.id,
                "project_id": existing.project_id,
                "amount_minor": existing.amount_minor,
                "category": existing.category,
                "journal_entry_id": existing.journal_entry_id
            }

    project = db.get(Project, payload.project_id)
    expense = db.get(Account, payload.expense_account_id)
    cash = db.get(Account, payload.cash_account_id)

    if not project or project.organization_id != payload.organization_id:
        raise HTTPException(404, "Project not found")

    if (
        not expense
        or expense.organization_id != payload.organization_id
        or expense.account_type != "expense"
        or not expense.active
    ):
        raise HTTPException(
            422,
            "Expense account must be an active expense account in this organization"
        )


    if (
        not cash
        or cash.organization_id != payload.organization_id
        or cash.account_type != "asset"
        or not cash.active
    ):
        raise HTTPException(
            422,
            "Cash account must be an active asset account in this organization"
        )

    # Enforce restricted-fund designation.
    if cash.restricted:
        if cash.project_id is None:
            raise HTTPException(
                422,
                "Restricted cash account must be designated to a project"
            )

        if cash.project_id != project.id:
            raise HTTPException(
                422,
                "Restricted funds can only be spent on their designated project"
            )

    # Respect project designation on the expense account.
    if expense.project_id is not None and expense.project_id != project.id:
        raise HTTPException(
            422,
            "Expense account is designated to a different project"
        )

    # Calculate total allocations for this project.
    allocated = db.scalar(
        select(func.coalesce(func.sum(Allocation.amount_minor), 0)).where(
            Allocation.organization_id == payload.organization_id,
            Allocation.project_id == project.id
        )
    ) or 0

    # Calculate total expenditure for this project.
    spent = db.scalar(
        select(func.coalesce(func.sum(Expenditure.amount_minor), 0)).where(
            Expenditure.organization_id == payload.organization_id,
            Expenditure.project_id == project.id
        )
    ) or 0

    if payload.amount_minor > int(allocated) - int(spent):
        raise HTTPException(
            422,
            "Expenditure exceeds remaining project allocation"
        )

    # Calculate allocations from this specific cash account to this project.
    source_allocated = db.scalar(
        select(func.coalesce(func.sum(Allocation.amount_minor), 0)).where(
            Allocation.organization_id == payload.organization_id,
            Allocation.project_id == project.id,
            Allocation.source_account_id == cash.id
        )
    ) or 0

    # Calculate previous expenditures from this same cash account.
    source_spent = db.scalar(
        select(func.coalesce(func.sum(Expenditure.amount_minor), 0)).where(
            Expenditure.organization_id == payload.organization_id,
            Expenditure.project_id == project.id,
            Expenditure.cash_account_id == cash.id
        )
    ) or 0

    if payload.amount_minor > int(source_allocated) - int(source_spent):
        raise HTTPException(
            422,
            "Expenditure exceeds allocation from the selected cash account"
        )

    if payload.amount_minor > balance(db, cash):
        raise HTTPException(422, "Expenditure exceeds cash balance")

    try:
        entry = JournalEntry(
            organization_id=payload.organization_id,
            reference=(
                f"EXP-{payload.organization_id}-"
                f"{payload.project_id}-"
                f"{db.query(Expenditure).count() + 1}"
            ),
            description=f"Project expenditure: {payload.category}",
            status="posted",
            lines=[
                JournalLine(
                    organization_id=payload.organization_id,
                    account_id=expense.id,
                    debit_minor=payload.amount_minor,
                    credit_minor=0,
                    project_id=project.id,
                    memo=payload.category
                ),
                JournalLine(
                    organization_id=payload.organization_id,
                    account_id=cash.id,
                    debit_minor=0,
                    credit_minor=payload.amount_minor,
                    project_id=project.id,
                    memo=payload.vendor_reference
                )
            ]
        )

        db.add(entry)
        db.flush()

        obj = Expenditure(
            organization_id=payload.organization_id,
            project_id=project.id,
            expense_account_id=expense.id,
            cash_account_id=cash.id,
            amount_minor=payload.amount_minor,
            category=payload.category,
            vendor_reference=payload.vendor_reference,
            journal_entry_id=entry.id,
            idempotency_key=idempotency_key
        )

        db.add(obj)
        db.flush()

        audit(
            db,
            payload.organization_id,
            "expenditure.recorded",
            "expenditure",
            obj.id,
            {
                "project_id": project.id,
                "amount_minor": payload.amount_minor,
                "category": payload.category
            },
            actor_user_id=current_user.id,
        )

        db.commit()

    except IntegrityError:
        db.rollback()

        # Another request may have committed the same key first.
        if idempotency_key:
            existing = db.scalar(
                select(Expenditure).where(
                    Expenditure.organization_id == payload.organization_id,
                    Expenditure.idempotency_key == idempotency_key
                )
            )

            if existing:
                same_request = (
                    existing.project_id == payload.project_id
                    and existing.expense_account_id == payload.expense_account_id
                    and existing.cash_account_id == payload.cash_account_id
                    and existing.amount_minor == payload.amount_minor
                    and existing.category == payload.category
                    and existing.vendor_reference == payload.vendor_reference
                )

                if same_request:
                    return {
                        "id": existing.id,
                        "project_id": existing.project_id,
                        "amount_minor": existing.amount_minor,
                        "category": existing.category,
                        "journal_entry_id": existing.journal_entry_id
                    }

                raise HTTPException(
                    409,
                    "Idempotency key was already used with different expenditure details"
                )

        raise

    except Exception:
        db.rollback()
        raise

    db.refresh(obj)

    return {
        "id": obj.id,
        "project_id": obj.project_id,
        "amount_minor": obj.amount_minor,
        "category": obj.category,
        "journal_entry_id": obj.journal_entry_id
    }


@app.get("/expenditures")
def list_expenditures(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db, current_user, organization_id
    )
    rows = db.scalars(
        select(Expenditure)
        .where(Expenditure.organization_id.in_(organization_ids))
        .order_by(Expenditure.id.desc())
        .limit(200)
    ).all()
    return [
        {
            "id": row.id,
            "organization_id": row.organization_id,
            "project_id": row.project_id,
            "expense_account_id": row.expense_account_id,
            "cash_account_id": row.cash_account_id,
            "amount_minor": row.amount_minor,
            "category": row.category,
            "vendor_reference": row.vendor_reference,
            "journal_entry_id": row.journal_entry_id,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]



@app.get("/transparency/projects")
def transparency(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db, current_user, organization_id
    )
    result = []

    for p in db.scalars(
        select(Project)
        .where(
            Project.organization_id.in_(organization_ids),
            Project.active.is_(True),
        )
        .order_by(Project.id)
    ).all():

        allocated = db.scalar(
            select(func.coalesce(func.sum(Allocation.amount_minor), 0)).where(
                Allocation.project_id == p.id
            )
        ) or 0

        spent = db.scalar(
            select(func.coalesce(func.sum(Expenditure.amount_minor), 0)).where(
                Expenditure.project_id == p.id
            )
        ) or 0

        result.append({
            "project_id": p.id,
            "name": p.name,
            "budget_minor": p.budget_minor,
            "allocated_minor": int(allocated),
            "spent_minor": int(spent),
            "remaining_allocation_minor": int(allocated) - int(spent),
            "unallocated_budget_minor": p.budget_minor - int(allocated),
            "budget_remaining_minor": p.budget_minor - int(spent)
        })

    return result


@app.get("/audit-logs")
def audit_logs(
    organization_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    organization_ids = authorized_organization_ids(
        db,
        current_user,
        organization_id,
        ("owner", "admin"),
    )
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.organization_id.in_(organization_ids))
        .order_by(AuditLog.id.desc())
        .limit(200)
    ).all()

    return [
        {
            "id": r.id,
            "organization_id": r.organization_id,
            "actor": r.actor,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "details": r.details,
            "created_at": r.created_at.isoformat()
        }
        for r in rows
    ]
