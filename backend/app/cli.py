"""Administration commands.

    python -m app.cli create-admin                 # asks for email, name and password (password is not echoed)
    python -m app.cli create-demo-users            # demo users from SEED_DEMO_* passwords in the environment / .env
    python -m app.cli list-users
    python -m app.cli fix-ml-alert-flags           # unmark open ML alerts that a real ML run has since confirmed

No password is ever stored in code. create-demo-users does nothing unless the passwords are given in the environment.
"""

import argparse
import getpass
import os
import sys

from pydantic import ValidationError
from sqlalchemy import select

from app.core.database import get_sessionmaker
from app.core.errors import DomainError
from app.models import Location, User
from app.models.enums import LocationType, UserRole
from app.schemas.users import PASSWORD_MIN, UserCreate
from app.services import user_service

DEMO_ADMIN_EMAIL = "admin@firstaid.example"


def _env(name: str) -> str | None:
    from dotenv import dotenv_values

    return os.environ.get(name) or dotenv_values(".env").get(name) or None


def create_admin() -> int:
    email = input("Admin email: ").strip()
    full_name = input("Full name: ").strip()
    password = getpass.getpass(f"Password (at least {PASSWORD_MIN} characters): ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    try:
        with get_sessionmaker()() as db:
            user = user_service.create_user(
                db, UserCreate(email=email, full_name=full_name, role=UserRole.ADMIN, password=password)
            )
    except (ValidationError, DomainError) as exc:
        print(f"Not created: {exc}", file=sys.stderr)
        return 1
    print(f"Admin {user.email} created.")
    return 0


def create_demo_users() -> int:
    admin_pw, local_pw = _env("SEED_DEMO_ADMIN_PASSWORD"), _env("SEED_DEMO_LOCAL_PASSWORD")
    if not admin_pw or not local_pw:
        print("No demo users created. To create them, set SEED_DEMO_ADMIN_PASSWORD and SEED_DEMO_LOCAL_PASSWORD\n"
              "(environment or backend/.env, at least 10 characters each) and run this again,\n"
              "or create a real admin with:  python -m app.cli create-admin")
        return 0
    created = []
    with get_sessionmaker()() as db:
        wanted = [UserCreate(email=DEMO_ADMIN_EMAIL, full_name="Demo Admin", role=UserRole.ADMIN, password=admin_pw)]
        for loc in db.scalars(select(Location).where(Location.location_type != LocationType.CENTRAL_WAREHOUSE)
                              .order_by(Location.id)).all():
            slug = "".join(ch for ch in loc.name.lower().split(" (")[0] if ch.isalnum() or ch == " ").split()
            wanted.append(UserCreate(email=f"{'.'.join(slug[:2])}@firstaid.example", full_name=f"{loc.name} user",
                                     role=UserRole.LOCAL_USER, location_id=loc.id, password=local_pw))
        for data in wanted:
            if db.scalar(select(User.id).where(User.email == data.email)):
                continue
            created.append(user_service.create_user(db, data).email)
    print("Created: " + (", ".join(created) if created else "nothing (all demo users exist)"))
    return 0


def list_users() -> int:
    with get_sessionmaker()() as db:
        for u in user_service.list_users(db):
            print(f"{u.id:>4}  {u.role.value:<10}  {'active' if u.is_active else 'inactive':<8}  {u.email:<40}  "
                  f"{u.location_name or ''}")
    return 0


def fix_ml_alert_flags() -> int:
    """One-off repair (bug fixed 10.12.2026: re-raising an alert did not update is_simulated). An unresolved ML alert
    still marked simulated is unmarked when the latest optimization run for its resource and location was a real ML
    run that raised alerts, i.e. the real model confirmed it. Alerts only the mock raised are listed, not changed.
    Safe to repeat."""
    from app.models import Alert
    from app.models.enums import AlertSource, AlertStatus
    from app.models.recommendation import OptimizationRun

    fixed, mock_only = [], []
    with get_sessionmaker()() as db:
        alerts = db.scalars(
            select(Alert).where(Alert.source == AlertSource.ML, Alert.is_simulated.is_(True),
                                Alert.status != AlertStatus.RESOLVED).with_for_update(of=Alert)
        ).all()
        for a in alerts:
            run = db.scalars(
                select(OptimizationRun).where(OptimizationRun.resource_id == a.resource_id,
                                              OptimizationRun.location_id == a.location_id)
                .order_by(OptimizationRun.id.desc()).limit(1)
            ).first()
            if run is not None and not run.is_simulated and run.alert_count > 0:
                a.is_simulated = False
                fixed.append(a.id)
            else:
                mock_only.append(a.id)
        db.commit()
    print(f"Unmarked (confirmed by a real ML run): {fixed or 'none'}")
    print(f"Left as simulated (no real ML run confirmed them): {mock_only or 'none'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = {"create-admin": create_admin, "create-demo-users": create_demo_users, "list-users": list_users,
                "fix-ml-alert-flags": fix_ml_alert_flags}
    parser.add_argument("command", choices=list(commands))
    return commands[parser.parse_args(argv).command]()


if __name__ == "__main__":
    sys.exit(main())
