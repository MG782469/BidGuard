"""Authentication and RBAC dependencies. Every request is tied to an identity, and its DB session is narrowed to
that identity's row-level-security context before any data query runs."""

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import AccessContext, get_db
from app.domain.states import Role
from app.models import User
from app.security.tokens import InvalidToken, verify_access_token


@dataclass(frozen=True)
class Caller:
    user: User
    role: str
    org_id: str | None

    @property
    def id(self) -> str:
        return self.user.id

    @property
    def is_officer(self) -> bool:
        return self.role in (Role.OFFICER, Role.ADMIN)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token.", headers={"WWW-Authenticate": "Bearer"})
    return header[7:].strip()


def current_caller(request: Request, db: Session = Depends(get_db)) -> Caller:
    try:
        identity = verify_access_token(_bearer(request))
    except InvalidToken as exc:
        raise HTTPException(401, "Invalid or expired token.", headers={"WWW-Authenticate": "Bearer"}) from exc

    if identity.external:
        user = db.execute(select(User).where(User.external_subject == identity.subject)).scalar_one_or_none()
        if user is None and identity.email:
            user = db.execute(select(User).where(User.email == identity.email.lower())).scalar_one_or_none()
            if user is not None:
                user.external_subject = identity.subject
                db.commit()
    else:
        user = db.get(User, identity.subject)
    if user is None or not user.is_active:
        raise HTTPException(401, "Unknown or disabled user.")

    # Role and organisation come from our own user record, never only from token claims.
    caller = Caller(user, user.role, user.org_id)
    db.rollback()  # end the lookup transaction; the next one starts with the narrowed RLS context
    db.info["access"] = AccessContext(caller.role, caller.org_id)
    request.state.caller = caller
    return caller


def require(*roles: str):
    def dependency(caller: Caller = Depends(current_caller)) -> Caller:
        if caller.role not in roles:
            raise HTTPException(403, "You do not have permission for this action.")
        return caller
    return dependency


officer_only = require(Role.OFFICER, Role.ADMIN)
bidder_only = require(Role.BIDDER)
admin_only = require(Role.ADMIN)
any_user = current_caller
