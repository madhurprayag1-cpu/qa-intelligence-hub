"""Shared ownership checks for domain routers (roadmap P1-2).

One rule everywhere: a caller may read or change a record only if they own it,
or their role is one of the privileged roles the route names. Missing records
and records owned by someone else both raise 404, so callers cannot probe
which IDs exist.
"""

from collections.abc import Iterable
from typing import Optional

from fastapi import HTTPException, status

from app.core.auth import User

DEFAULT_PRIVILEGED_ROLES: frozenset[str] = frozenset({"admin", "staff"})


def is_privileged(user: User, privileged_roles: Optional[Iterable[str]] = None) -> bool:
    roles = DEFAULT_PRIVILEGED_ROLES if privileged_roles is None else frozenset(privileged_roles)
    return user.role == "admin" or user.role in roles


def assert_owner_or_role(
    user: User,
    owner_user_id: Optional[int],
    *,
    privileged_roles: Optional[Iterable[str]] = None,
    not_found_detail: str = "Not found",
) -> None:
    """Raise 404 unless ``user`` owns the record or holds a privileged role."""
    if is_privileged(user, privileged_roles):
        return
    if owner_user_id is None or int(owner_user_id) != int(user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
