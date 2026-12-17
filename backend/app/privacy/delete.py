"""One-button delete (DPDP right to erasure).

``delete_everything`` counts the user's rows in every user-owned table, deletes the user row
(every other table cascades from ``users.id`` with ON DELETE CASCADE), then runs a COUNT query
per table to prove nothing is left for that user id. If anything remains it raises
:class:`DeletionIncomplete` and the caller must not report success.

Nothing personal is logged: only table names and row counts.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import Table, delete, func, select
from sqlalchemy.orm import Session

from app.db.models import User
from app.privacy.errors import DeletionIncomplete, UserNotFound
from app.privacy.notice import user_tables

__all__ = ["DeletionIncomplete", "UserNotFound", "count_rows", "delete_everything"]

logger = logging.getLogger("proofcv.privacy")


def _owner_column(table: Table) -> Any:
    return table.c.id if table.name == "users" else table.c.user_id


def count_rows(session: Session, user_id: uuid.UUID) -> dict[str, int]:
    """Rows held for ``user_id`` in ``users`` and every user-owned table (COUNT queries)."""
    counts: dict[str, int] = {}
    for table in user_tables():
        stmt = select(func.count()).select_from(table).where(_owner_column(table) == user_id)
        counts[table.name] = int(session.scalar(stmt) or 0)
    return counts


def _expunge_owned(session: Session, user_id: uuid.UUID) -> None:
    """Detach every loaded ORM object of this user, so none is flushed or refreshed later."""
    for obj in list(session.identity_map.values()):
        owner = obj.id if isinstance(obj, User) else getattr(obj, "user_id", None)
        if owner == user_id:
            session.expunge(obj)


def delete_everything(
    session: Session, user_id: uuid.UUID, *, commit: bool = True
) -> dict[str, int]:
    """Delete the user and everything they own; return the rows deleted per table.

    With ``commit=True`` (the default) the delete is committed before the verification, so the
    COUNT queries check what is really stored. With ``commit=False`` it is only flushed and
    verified inside the caller's transaction (the caller commits).

    Raises :class:`UserNotFound` if there is no such user (nothing is deleted) and
    :class:`DeletionIncomplete` if any row for the user survives.
    """
    session.flush()
    before = count_rows(session, user_id)
    if before["users"] == 0:
        raise UserNotFound("no such user")

    _expunge_owned(session, user_id)
    session.execute(delete(User).where(User.id == user_id))
    session.flush()
    if commit:
        session.commit()

    remaining = {name: n for name, n in count_rows(session, user_id).items() if n}
    if remaining:
        logger.error("privacy delete left rows behind in: %s", ", ".join(sorted(remaining)))
        raise DeletionIncomplete(remaining)
    logger.info("privacy delete removed %d rows", sum(before.values()))
    return before
