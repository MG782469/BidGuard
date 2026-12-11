"""OIDC-compatible identity.

BidGuard signs its own RS256 access tokens and publishes a discovery document and JWKS, so any OIDC-aware
gateway can validate them. When OIDC_ISSUER is set, access tokens from that external provider (Keycloak,
Azure AD, a state SSO) are accepted too, verified against the provider's JWKS.
"""

import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from functools import cache

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import settings
from app.models import utcnow

log = logging.getLogger(__name__)

KEY_ID = "bidguard-1"


@cache
def _private_key() -> rsa.RSAPrivateKey:
    path = settings.data_dir / "jwt_signing_key.pem"
    if path.exists():
        return serialization.load_pem_private_key(path.read_bytes(), password=None)
    if settings.env == "production":
        raise RuntimeError(f"Provide the token signing key at {path} in production.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    log.warning("Generated a development token signing key at %s", path)
    return key


def jwks() -> dict:
    public = jwt.algorithms.RSAAlgorithm.to_jwk(_private_key().public_key(), as_dict=True)
    return {"keys": [{**public, "kid": KEY_ID, "use": "sig", "alg": "RS256"}]}


def discovery() -> dict:
    base = settings.public_url.rstrip("/")
    return {
        "issuer": base,
        "jwks_uri": f"{base}/.well-known/jwks.json",
        "token_endpoint": f"{base}/api/auth/login",
        "id_token_signing_alg_values_supported": ["RS256"],
        "subject_types_supported": ["public"],
        "response_types_supported": ["token"],
        "claims_supported": ["sub", "email", "name", "role", "org_id"],
    }


def issue_access_token(user_id: str, email: str, name: str, role: str, org_id: str | None) -> tuple[str, str]:
    now = utcnow()
    expires = now + timedelta(minutes=settings.access_token_minutes)
    claims = {
        "iss": settings.public_url.rstrip("/"), "aud": settings.jwt_audience, "sub": user_id,
        "email": email, "name": name, "role": role, "org_id": org_id,
        "iat": int(now.timestamp()), "exp": int(expires.timestamp()), "jti": secrets.token_hex(8),
    }
    token = jwt.encode(claims, _private_key(), algorithm="RS256", headers={"kid": KEY_ID})
    return token, expires.isoformat()


@dataclass(frozen=True)
class TokenIdentity:
    subject: str
    email: str | None
    name: str | None
    role: str | None
    org_id: str | None
    external: bool


class InvalidToken(Exception):
    pass


@cache
def _external_jwks_client() -> jwt.PyJWKClient:
    url = settings.external_oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
    import json
    import urllib.request
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - configured issuer URL
        config = json.load(response)
    return jwt.PyJWKClient(config["jwks_uri"])


def verify_access_token(token: str) -> TokenIdentity:
    try:
        header = jwt.get_unverified_header(token)
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise InvalidToken("Malformed token.") from exc

    if unverified.get("iss") == settings.public_url.rstrip("/") and header.get("kid") == KEY_ID:
        try:
            claims = jwt.decode(token, _private_key().public_key(), algorithms=["RS256"],
                                audience=settings.jwt_audience, issuer=settings.public_url.rstrip("/"))
        except jwt.PyJWTError as exc:
            raise InvalidToken(str(exc)) from exc
        return TokenIdentity(claims["sub"], claims.get("email"), claims.get("name"), claims.get("role"),
                             claims.get("org_id"), external=False)

    if settings.external_oidc_issuer and unverified.get("iss") == settings.external_oidc_issuer.rstrip("/"):
        try:
            signing_key = _external_jwks_client().get_signing_key_from_jwt(token)
            claims = jwt.decode(token, signing_key.key, algorithms=["RS256", "ES256"],
                                audience=settings.external_oidc_audience or settings.jwt_audience,
                                issuer=settings.external_oidc_issuer.rstrip("/"))
        except jwt.PyJWTError as exc:
            raise InvalidToken(str(exc)) from exc
        return TokenIdentity(claims["sub"], claims.get("email"), claims.get("name"),
                             claims.get(settings.external_oidc_role_claim), None, external=True)

    raise InvalidToken("Unknown token issuer.")


def new_refresh_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(48)
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()
