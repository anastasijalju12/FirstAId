"""First-run setup, run by the container before the API starts (after `alembic upgrade head`).

- SEED_DEMO=true and an empty database: load the synthetic demo data (and the demo users, if their
  SEED_DEMO_*_PASSWORD are set). It never touches a database that already has data.
- FIRST_ADMIN_EMAIL + FIRST_ADMIN_PASSWORD and no active admin yet: create that admin.

Both are idempotent: restarting the container does nothing more. No password is printed.
"""

import os
import sys

from sqlalchemy import select

from app.core.database import get_sessionmaker
from app.models import Resource, User
from app.models.enums import UserRole


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def main() -> int:
    with get_sessionmaker()() as db:
        empty = db.scalar(select(Resource.id).limit(1)) is None
        has_admin = db.scalar(select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True)).limit(1))

    if _flag("SEED_DEMO") and empty:
        from app import seed

        print("Empty database and SEED_DEMO=true: loading synthetic demo data (this takes a minute)...", flush=True)
        seed.run(reset_first=False)
        with get_sessionmaker()() as db:
            has_admin = db.scalar(select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True)).limit(1))
    elif _flag("SEED_DEMO"):
        print("SEED_DEMO=true but the database already has data: not seeding again.", flush=True)

    email, password = os.environ.get("FIRST_ADMIN_EMAIL"), os.environ.get("FIRST_ADMIN_PASSWORD")
    if email and password and not has_admin:
        from app.schemas.users import UserCreate
        from app.services import user_service

        with get_sessionmaker()() as db:
            user = user_service.create_user(db, UserCreate(
                email=email, full_name=os.environ.get("FIRST_ADMIN_NAME") or "Administrator",
                role=UserRole.ADMIN, password=password))
        print(f"First admin {user.email} created.", flush=True)
        has_admin = True

    if not has_admin:
        print("No administrator yet. Create one with:\n"
              "  docker compose run --rm backend python -m app.cli create-admin", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
