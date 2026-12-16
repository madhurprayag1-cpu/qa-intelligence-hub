"""Seed the code-defined DEMO_USERS into ``users`` (gap-review S2).

Rows that name an owner (owner_user_id) need that user to exist first, so any
seed that writes such rows calls :func:`seed_users` before it. Insert-only and
idempotent: a user whose id already exists is left exactly as it is, so it is
safe on every run and never touches legacy rows. Migration e6f7a8b9c0d1
inserts the same users on a migrated database; this covers databases built
another way (for example ``Base.metadata.create_all``).
"""

from sqlalchemy import select

from app.core.auth import DEMO_USERS
from app.db.database import SessionLocal
from app.models.user import UserModel


def demo_user_rows() -> list[dict]:
    """users rows for DEMO_USERS: id, email, name, role (never the password)."""
    return [
        {"id": int(u["id"]), "email": u["email"], "name": u["name"], "role": u["role"], "source": "demo"}
        for u in DEMO_USERS.values()
    ]


def ensure_demo_users(db) -> int:
    """Add the missing demo users to the session ``db`` (no commit). Returns how many were added."""
    rows = demo_user_rows()
    existing = set(db.execute(select(UserModel.id).where(UserModel.id.in_([r["id"] for r in rows]))).scalars())
    missing = [row for row in rows if row["id"] not in existing]
    for row in missing:
        db.add(UserModel(**row))
    if missing:
        db.flush()
    return len(missing)


def seed_users(session_factory=None) -> int:
    """Insert missing demo users and commit. Returns how many were added."""
    db = (session_factory or SessionLocal)()
    try:
        added = ensure_demo_users(db)
        db.commit()
        print(f"User seed completed successfully ({added} added).")
        return added
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    seed_users()
