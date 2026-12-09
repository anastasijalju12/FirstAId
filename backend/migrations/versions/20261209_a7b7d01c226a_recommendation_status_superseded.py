"""recommendation status SUPERSEDED

Revision ID: a7b7d01c226a
Revises: 9b0ce85279e0
Create Date: 2026-12-09 17:41:56.925937

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7b7d01c226a'
down_revision: Union[str, None] = '9b0ce85279e0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OLD = ("PENDING", "ACCEPTED", "MODIFIED", "REJECTED", "COMPLETED")
NEW = OLD + ("SUPERSEDED",)
NAME = "ck_recommendations_recommendation_status"


def _check(values: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "recommendations", type_="check")
    op.create_check_constraint(op.f(NAME), "recommendations", _check(NEW))


def downgrade() -> None:
    op.execute("UPDATE recommendations SET status = 'REJECTED' WHERE status = 'SUPERSEDED'")
    op.drop_constraint(op.f(NAME), "recommendations", type_="check")
    op.create_check_constraint(op.f(NAME), "recommendations", _check(OLD))
