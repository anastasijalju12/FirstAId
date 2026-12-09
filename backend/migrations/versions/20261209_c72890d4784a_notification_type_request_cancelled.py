"""notification type request cancelled

Revision ID: c72890d4784a
Revises: 710a44ecde09
Create Date: 2026-12-09 23:05:11.341625

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c72890d4784a'
down_revision: Union[str, None] = '710a44ecde09'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OLD = ("NEW_ALERT", "ORDER_REQUEST", "REQUEST_APPROVED", "REQUEST_REJECTED", "NEW_RECOMMENDATIONS")
NEW = OLD + ("REQUEST_CANCELLED",)
NAME = "ck_notifications_notification_type"


def _check(values: tuple[str, ...]) -> str:
    return "type IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "notifications", type_="check")
    op.create_check_constraint(op.f(NAME), "notifications", _check(NEW))


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE type = 'REQUEST_CANCELLED'")
    op.drop_constraint(op.f(NAME), "notifications", type_="check")
    op.create_check_constraint(op.f(NAME), "notifications", _check(OLD))
