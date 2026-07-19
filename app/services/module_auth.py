"""Machine-to-machine auth for the Open Roots module surface (/module/v1).

Trust model: Open Roots holds a shared client secret and signs SHORT-LIVED
service tokens (client-credentials style). Token format matches the existing
stdlib session scheme — ``base64url(json claims).hmac_sha256(secret)`` — so no
new dependencies are introduced (Vercel size budget). Validated claims:

- ``iss``  must equal the configured client id (issuer),
- ``aud``  must be ``"agave-field"`` (audience),
- ``exp``  must be in the future (short TTL — replay window is bounded),
- ``org``  the EXTERNAL Open Roots organization UUID the call acts for,
- ``jti``  unique token id (logged for traceability),
- ``scopes`` optional permission claims (reserved; module calls currently act
  with machine authority inside their mapped organization only).

Rotation: set a new OPEN_ROOTS_CLIENT_SECRET on both sides. The module surface
is DISABLED (503) until a secret is configured, so standalone deployments
expose no machine surface at all.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from typing import Optional

from app.config import settings

AUDIENCE = "agave-field"


class ModuleAuthError(Exception):
    """Invalid / expired / mis-scoped service token."""


@dataclass(frozen=True)
class ServiceTokenClaims:
    issuer: str
    external_org_id: Optional[str]
    installation_id: Optional[str]
    jti: str
    scopes: tuple[str, ...]


def module_enabled() -> bool:
    return bool(settings.open_roots_client_secret)


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64d(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _sign(payload_b64: str, secret: str) -> str:
    return hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()


def mint_service_token(
    *,
    external_org_id: Optional[str] = None,
    installation_id: Optional[str] = None,
    scopes: Optional[list[str]] = None,
    ttl_seconds: Optional[int] = None,
    secret: Optional[str] = None,
    issuer: Optional[str] = None,
) -> str:
    """Mint a token exactly as Open Roots would. Used by tests, local tooling,
    and the integration docs — production tokens are minted by Open Roots."""
    claims = {
        "iss": issuer or settings.open_roots_client_id,
        "aud": AUDIENCE,
        "iat": int(time.time()),
        "exp": int(time.time()) + (ttl_seconds or settings.open_roots_service_token_ttl_seconds),
        "jti": str(uuid.uuid4()),
        "org": external_org_id,
        "installation_id": installation_id,
        "scopes": scopes or [],
    }
    payload_b64 = _b64e(json.dumps(claims, separators=(",", ":")).encode())
    return f"{payload_b64}.{_sign(payload_b64, secret or settings.open_roots_client_secret)}"


def validate_service_token(token: str) -> ServiceTokenClaims:
    if not module_enabled():
        raise ModuleAuthError("Module integration is not configured")
    try:
        payload_b64, _, signature = token.partition(".")
        if not payload_b64 or not signature:
            raise ModuleAuthError("Malformed service token")
        expected = _sign(payload_b64, settings.open_roots_client_secret)
        if not hmac.compare_digest(signature, expected):
            raise ModuleAuthError("Bad service-token signature")
        claims = json.loads(_b64d(payload_b64))
    except ModuleAuthError:
        raise
    except Exception:
        raise ModuleAuthError("Malformed service token")

    if claims.get("aud") != AUDIENCE:
        raise ModuleAuthError("Service token audience mismatch")
    if settings.open_roots_client_id and claims.get("iss") != settings.open_roots_client_id:
        raise ModuleAuthError("Unknown service token issuer")
    if int(claims.get("exp", 0)) < int(time.time()):
        raise ModuleAuthError("Service token expired")
    return ServiceTokenClaims(
        issuer=str(claims.get("iss")),
        external_org_id=claims.get("org"),
        installation_id=claims.get("installation_id"),
        jti=str(claims.get("jti") or ""),
        scopes=tuple(claims.get("scopes") or ()),
    )
