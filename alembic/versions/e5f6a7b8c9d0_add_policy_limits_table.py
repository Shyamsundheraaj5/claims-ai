"""add policy_limits table

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-28 14:02:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    policy_limits = op.create_table(
        "policy_limits",
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("max_amount_inr", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("submission_deadline_days", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("category"),
    )
    op.bulk_insert(
        policy_limits,
        [
            {"category": "travel", "max_amount_inr": 50000.00, "submission_deadline_days": 30},
            {"category": "meal", "max_amount_inr": 5000.00, "submission_deadline_days": 14},
            {"category": "medical", "max_amount_inr": 25000.00, "submission_deadline_days": 45},
            {"category": "office", "max_amount_inr": 15000.00, "submission_deadline_days": 30},
            {"category": "motor", "max_amount_inr": 50000.00, "submission_deadline_days": 30},
            {"category": "general", "max_amount_inr": 10000.00, "submission_deadline_days": 30},
        ],
    )


def downgrade() -> None:
    op.drop_table("policy_limits")
