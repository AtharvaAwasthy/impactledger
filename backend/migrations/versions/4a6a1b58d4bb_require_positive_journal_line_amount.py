"""require positive journal line amount

Revision ID: 4a6a1b58d4bb
Revises: 5f0e972561c8
"""

from alembic import op


revision = "4a6a1b58d4bb"
down_revision = "5f0e972561c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    recreate_mode = (
        "always" if op.get_bind().dialect.name == "sqlite" else "auto"
    )
    with op.batch_alter_table(
        "journal_lines",
        recreate=recreate_mode,
    ) as batch_op:
        batch_op.create_check_constraint(
            "ck_journal_lines_positive_side",
            "debit_minor > 0 OR credit_minor > 0",
        )


def downgrade() -> None:
    recreate_mode = (
        "always" if op.get_bind().dialect.name == "sqlite" else "auto"
    )
    with op.batch_alter_table(
        "journal_lines",
        recreate=recreate_mode,
    ) as batch_op:
        batch_op.drop_constraint(
            "ck_journal_lines_positive_side",
            type_="check",
        )
