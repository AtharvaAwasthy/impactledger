
"""Enforce organization ownership.

Revision ID: 5f0e972561c8
Revises: 9a595659b8e3
"""

from alembic import op
import sqlalchemy as sa


revision = "5f0e972561c8"
down_revision = "9a595659b8e3"
branch_labels = None
depends_on = None


FK_NAMING_CONVENTION = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
}


def _foreign_key_name(
    connection,
    table_name,
    columns,
    referred_table,
    sqlite_fallback,
):
    for foreign_key in sa.inspect(connection).get_foreign_keys(table_name):
        if (
            foreign_key["constrained_columns"] == columns
            and foreign_key["referred_table"] == referred_table
        ):
            return foreign_key["name"] or sqlite_fallback
    return sqlite_fallback


def upgrade():
    connection = op.get_bind()
    recreate_mode = "always" if connection.dialect.name == "sqlite" else "auto"

    # 1. Add composite candidate keys to parent tables.
    with op.batch_alter_table(
    "projects",
    recreate=recreate_mode,
    naming_convention=FK_NAMING_CONVENTION,
    table_args=(
        sa.CheckConstraint("budget_minor >= 0"),
    ),
) as batch_op:
        batch_op.create_unique_constraint(
            "uq_projects_org_id",
            ["organization_id", "id"],
        )

    with op.batch_alter_table(
        "accounts",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
    ) as batch_op:
        batch_op.create_unique_constraint(
            "uq_accounts_org_id",
            ["organization_id", "id"],
        )

    with op.batch_alter_table(
        "journal_entries",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
    ) as batch_op:
        batch_op.create_unique_constraint(
            "uq_journal_entries_org_id",
            ["organization_id", "id"],
        )

    # 2. Add nullable organization_id to journal_lines.
    with op.batch_alter_table(
        "journal_lines",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
        table_args=(
            sa.CheckConstraint("debit_minor >= 0"),
            sa.CheckConstraint("credit_minor >= 0"),
            sa.CheckConstraint(
                "NOT (debit_minor > 0 AND credit_minor > 0)"
            ),
        ),
    ) as batch_op:
        batch_op.add_column(
            sa.Column("organization_id", sa.Integer(), nullable=True)
        )

    # 3. Backfill organization_id from the associated journal entry.
    connection.execute(
        sa.text("""
            UPDATE journal_lines
            SET organization_id = (
                SELECT journal_entries.organization_id
                FROM journal_entries
                WHERE journal_entries.id = journal_lines.entry_id
            )
        """)
    )

    missing = connection.execute(
        sa.text("""
            SELECT COUNT(*)
            FROM journal_lines
            WHERE organization_id IS NULL
        """)
    ).scalar_one()

    if missing:
        raise RuntimeError(
            f"Migration stopped: {missing} journal lines "
            "could not be assigned an organization."
        )

    # 4. Replace journal_lines' old single-column foreign keys.
    with op.batch_alter_table(
        "journal_lines",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
        table_args=(
            sa.CheckConstraint("debit_minor >= 0"),
            sa.CheckConstraint("credit_minor >= 0"),
            sa.CheckConstraint(
                "NOT (debit_minor > 0 AND credit_minor > 0)"
            ),
        ),
    ) as batch_op:
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "journal_lines",
                ["entry_id"],
                "journal_entries",
                "fk_journal_lines_entry_id_journal_entries",
            ),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "journal_lines",
                ["account_id"],
                "accounts",
                "fk_journal_lines_account_id_accounts",
            ),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "journal_lines",
                ["project_id"],
                "projects",
                "fk_journal_lines_project_id_projects",
            ),
            type_="foreignkey",
        )

        batch_op.alter_column(
            "organization_id",
            existing_type=sa.Integer(),
            nullable=False,
        )

        batch_op.create_foreign_key(
            "fk_journal_lines_organization_id_organizations",
            "organizations",
            ["organization_id"],
            ["id"],
        )

        batch_op.create_foreign_key(
            "fk_journal_lines_org_entry",
            "journal_entries",
            ["organization_id", "entry_id"],
            ["organization_id", "id"],
        )

        batch_op.create_foreign_key(
            "fk_journal_lines_org_account",
            "accounts",
            ["organization_id", "account_id"],
            ["organization_id", "id"],
        )

        batch_op.create_foreign_key(
            "fk_journal_lines_org_project",
            "projects",
            ["organization_id", "project_id"],
            ["organization_id", "id"],
        )

    # 5. Enforce account/project organization ownership.
    with op.batch_alter_table(
        "accounts",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
    ) as batch_op:
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "accounts",
                ["project_id"],
                "projects",
                "fk_accounts_project_id_projects",
            ),
            type_="foreignkey",
        )

        batch_op.create_foreign_key(
            "fk_accounts_org_project",
            "projects",
            ["organization_id", "project_id"],
            ["organization_id", "id"],
        )

    # 6. Enforce allocation ownership.
    with op.batch_alter_table(
        "allocations",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
        table_args=(
        sa.CheckConstraint("amount_minor > 0"),
    ),
    ) as batch_op:
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "allocations",
                ["project_id"],
                "projects",
                "fk_allocations_project_id_projects",
            ),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "allocations",
                ["source_account_id"],
                "accounts",
                "fk_allocations_source_account_id_accounts",
            ),
            type_="foreignkey",
        )

        batch_op.create_foreign_key(
            "fk_allocations_org_project",
            "projects",
            ["organization_id", "project_id"],
            ["organization_id", "id"],
        )

        batch_op.create_foreign_key(
            "fk_allocations_org_account",
            "accounts",
            ["organization_id", "source_account_id"],
            ["organization_id", "id"],
        )

    # 7. Enforce expenditure ownership.
    with op.batch_alter_table(
        "expenditures",
    recreate=recreate_mode,
        naming_convention=FK_NAMING_CONVENTION,
        table_args=(
        sa.CheckConstraint("amount_minor > 0"),
    ),
    ) as batch_op:
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "expenditures",
                ["project_id"],
                "projects",
                "fk_expenditures_project_id_projects",
            ),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "expenditures",
                ["expense_account_id"],
                "accounts",
                "fk_expenditures_expense_account_id_accounts",
            ),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "expenditures",
                ["cash_account_id"],
                "accounts",
                "fk_expenditures_cash_account_id_accounts",
            ),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            _foreign_key_name(
                connection,
                "expenditures",
                ["journal_entry_id"],
                "journal_entries",
                "fk_expenditures_journal_entry_id_journal_entries",
            ),
            type_="foreignkey",
        )

        batch_op.create_foreign_key(
            "fk_expenditures_org_project",
            "projects",
            ["organization_id", "project_id"],
            ["organization_id", "id"],
        )

        batch_op.create_foreign_key(
            "fk_expenditures_org_expense_account",
            "accounts",
            ["organization_id", "expense_account_id"],
            ["organization_id", "id"],
        )

        batch_op.create_foreign_key(
            "fk_expenditures_org_cash_account",
            "accounts",
            ["organization_id", "cash_account_id"],
            ["organization_id", "id"],
        )

        batch_op.create_foreign_key(
            "fk_expenditures_org_journal_entry",
            "journal_entries",
            ["organization_id", "journal_entry_id"],
            ["organization_id", "id"],
        )

    # 8. Ensure the idempotency index survived the table rebuild.
    inspector = sa.inspect(connection)

    existing_indexes = {
        index["name"]
        for index in inspector.get_indexes("expenditures")
    }

    if "uq_expenditure_org_idempotency" not in existing_indexes:
        op.create_index(
            "uq_expenditure_org_idempotency",
            "expenditures",
            ["organization_id", "idempotency_key"],
            unique=True,
        )


def downgrade():
    raise NotImplementedError(
        "Ownership constraints require a separately reviewed downgrade."
    )
