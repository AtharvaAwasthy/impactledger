"""restore journal line check constraints

Revision ID: b218642b9309
Revises: 4a6a1b58d4bb
"""

from alembic import op


revision = "b218642b9309"
down_revision = "4a6a1b58d4bb"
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
            "ck_journal_lines_debit_nonnegative",
            "debit_minor >= 0",
        )
        batch_op.create_check_constraint(
            "ck_journal_lines_credit_nonnegative",
            "credit_minor >= 0",
        )
        batch_op.create_check_constraint(
            "ck_journal_lines_one_sided",
            "NOT (debit_minor > 0 AND credit_minor > 0)",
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
            "ck_journal_lines_debit_nonnegative",
            type_="check",
        )
        batch_op.drop_constraint(
            "ck_journal_lines_credit_nonnegative",
            type_="check",
        )
        batch_op.drop_constraint(
            "ck_journal_lines_one_sided",
            type_="check",
        )
