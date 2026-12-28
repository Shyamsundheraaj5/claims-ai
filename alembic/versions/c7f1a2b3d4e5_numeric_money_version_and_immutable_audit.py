"""numeric money, claim version lock, and immutable audit_logs trigger

Revision ID: c7f1a2b3d4e5
Revises: 8b3f4b9daca4
Create Date: 2026-12-28 07:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c7f1a2b3d4e5"
down_revision: Union[str, Sequence[str], None] = "8b3f4b9daca4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "claims",
        "amount",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=12, scale=2),
        existing_nullable=False,
        postgresql_using="ROUND(amount::numeric, 2)",
    )
    op.alter_column(
        "claims",
        "estimated_repair_cost",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=12, scale=2),
        existing_nullable=True,
        postgresql_using="ROUND(estimated_repair_cost::numeric, 2)",
    )
    op.alter_column(
        "claims",
        "indicative_net_amount",
        existing_type=sa.Float(),
        type_=sa.Numeric(precision=12, scale=2),
        existing_nullable=True,
        postgresql_using="ROUND(indicative_net_amount::numeric, 2)",
    )
    op.add_column(
        "claims",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only: % is not allowed', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs;")
    op.execute(
        """
        CREATE TRIGGER trg_audit_logs_immutable
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs;")
    op.execute("DROP FUNCTION IF EXISTS prevent_audit_log_mutation();")

    op.drop_column("claims", "version")
    op.alter_column(
        "claims",
        "indicative_net_amount",
        existing_type=sa.Numeric(precision=12, scale=2),
        type_=sa.Float(),
        existing_nullable=True,
    )
    op.alter_column(
        "claims",
        "estimated_repair_cost",
        existing_type=sa.Numeric(precision=12, scale=2),
        type_=sa.Float(),
        existing_nullable=True,
    )
    op.alter_column(
        "claims",
        "amount",
        existing_type=sa.Numeric(precision=12, scale=2),
        type_=sa.Float(),
        existing_nullable=False,
    )
