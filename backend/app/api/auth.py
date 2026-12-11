"""Login, registration, refresh-token rotation, logout, user admin, and the OIDC discovery endpoints."""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import dto
from app.config import settings
from app.db import get_db
from app.domain.states import Role
from app.models import Organization, RefreshToken, User, new_id, utcnow
from app.security import tokens
from app.security.crypto import encrypt_text, keyed_hash
from app.security.deps import Caller, admin_only, any_user
from app.security.passwords import hash_password, password_problems, verify_password
from app.security.ratelimit import limiter
from app.services import audit

router = APIRouter(prefix="/api/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/users", tags=["users"])
oidc_router = APIRouter(tags=["oidc"])

_DUMMY_HASH = hash_password("timing-equaliser-1")


def _session(db: Session, user: User, family: str | None = None) -> dict:
    access, access_exp = tokens.issue_access_token(user.id, user.email, user.full_name, user.role, user.org_id)
    raw, hashed = tokens.new_refresh_token()
    expires = utcnow() + timedelta(days=settings.refresh_token_days)
    db.add(RefreshToken(user_id=user.id, token_hash=hashed, family=family or new_id(), expires_at=expires))
    return {"accessToken": access, "accessTokenExpiresAt": access_exp, "refreshToken": raw,
            "refreshTokenExpiresAt": expires.isoformat(), "user": dto.user(user)}


@router.post("/login", dependencies=[Depends(limiter("auth"))])
def login(body: dto.LoginBody, db: Session = Depends(get_db)) -> dict:
    user = db.execute(select(User).where(User.email == body.email.strip().lower())).scalar_one_or_none()
    ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok or not user.is_active:
        audit.record(db, user.id if user else None, "auth.login_failed", "User", user.id if user else "-",
                     {"email": body.email.strip().lower()[:254]})
        db.commit()
        raise HTTPException(401, "Invalid email or password.")
    result = _session(db, user)
    audit.record(db, user.id, "auth.login", "User", user.id, {})
    db.commit()
    return result


@router.post("/register", dependencies=[Depends(limiter("auth"))])
def register(body: dto.RegisterBody, db: Session = Depends(get_db)) -> dict:
    email = body.email.strip().lower()
    if problems := password_problems(body.password):
        raise HTTPException(422, " ".join(problems))
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(409, "An account with this email already exists.")
    pan = body.pan.upper()
    if db.execute(select(Organization).where(Organization.pan_hash == keyed_hash(pan))).scalar_one_or_none():
        raise HTTPException(409, "An organisation with this PAN is already registered.")
    org = Organization(legal_name=body.organization_name.strip(), pan_enc=encrypt_text(pan), pan_hash=keyed_hash(pan),
                       pan_last4=pan[-4:], category=body.category)
    db.add(org)
    try:
        db.flush()  # under RLS an anonymous caller cannot read other organisations, so the unique index decides
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "An organisation with this PAN is already registered.") from exc
    user = User(email=email, full_name=body.full_name.strip(), role=Role.BIDDER, org_id=org.id,
                password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
    audit.record(db, user.id, "auth.registered", "Organization", org.id, {"category": org.category})
    result = _session(db, user)
    db.commit()
    return result


@router.post("/refresh", dependencies=[Depends(limiter("auth"))])
def refresh(body: dto.RefreshBody, db: Session = Depends(get_db)) -> dict:
    token = db.execute(select(RefreshToken).where(
        RefreshToken.token_hash == tokens.hash_refresh_token(body.refresh_token))).scalar_one_or_none()
    if token is None:
        raise HTTPException(401, "Session expired.")
    if token.revoked_at is not None:
        # Reuse of a rotated token means it was stolen: revoke the whole family.
        db.execute(update(RefreshToken).where(RefreshToken.family == token.family, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=utcnow()))
        audit.record(db, token.user_id, "auth.refresh_reuse_detected", "User", token.user_id, {})
        db.commit()
        raise HTTPException(401, "Session expired.")
    user = db.get(User, token.user_id)
    if token.expires_at < utcnow() or user is None or not user.is_active:
        raise HTTPException(401, "Session expired.")
    token.revoked_at = utcnow()
    result = _session(db, user, token.family)
    db.commit()
    return result


@router.post("/logout", status_code=204)
def logout(body: dto.RefreshBody, db: Session = Depends(get_db)) -> None:
    token = db.execute(select(RefreshToken).where(
        RefreshToken.token_hash == tokens.hash_refresh_token(body.refresh_token))).scalar_one_or_none()
    if token is not None:
        db.execute(update(RefreshToken).where(RefreshToken.family == token.family, RefreshToken.revoked_at.is_(None))
                   .values(revoked_at=utcnow()))
        db.commit()


@router.get("/me")
def me(caller: Caller = Depends(any_user)) -> dict:
    return dto.user(caller.user)


@users_router.post("")
def create_user(body: dto.CreateUserBody, caller: Caller = Depends(admin_only), db: Session = Depends(get_db)) -> dict:
    if body.role == Role.BIDDER:
        raise HTTPException(422, "Bidders register themselves with their organisation.")
    if problems := password_problems(body.password):
        raise HTTPException(422, " ".join(problems))
    email = body.email.strip().lower()
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(409, "An account with this email already exists.")
    user = User(email=email, full_name=body.full_name.strip(), role=body.role, password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
    audit.record(db, caller.id, "user.created", "User", user.id, {"role": user.role})
    db.commit()
    return dto.user(user)


@users_router.get("")
def list_users(_: Caller = Depends(admin_only), db: Session = Depends(get_db)) -> list[dict]:
    return [dto.user(u) for u in db.execute(select(User).order_by(User.created_at)).scalars()]


@oidc_router.get("/.well-known/openid-configuration")
def openid_configuration() -> dict:
    return tokens.discovery()


@oidc_router.get("/.well-known/jwks.json")
def jwks() -> dict:
    return tokens.jwks()
