"""Supabase Auth token verification and authenticated request context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

try:
    import jwt
    from jwt import PyJWKClient
except ImportError:  # Dependency is installed from requirements.txt in deployed environments.
    jwt = None
    PyJWKClient = None
from fastapi import HTTPException, Request

from app.config import SUPABASE_PUBLISHABLE_KEY, SUPABASE_URL


@dataclass(frozen=True)
class UserContext:
    user_id: str
    access_token: str


_jwks: Any = None


def _decode_token(token: str) -> dict[str, Any]:
    global _jwks
    if jwt is None:
        raise HTTPException(status_code=503, detail="Server dependency PyJWT is missing. Install requirements.txt.")
    try:
        if not token or len(token) > 16384:
            raise ValueError("Malformed token")
        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg", "")
        if algorithm == "HS256":
            if not SUPABASE_PUBLISHABLE_KEY:
                raise ValueError("Supabase verification key is not configured")
            claims = jwt.decode(
                token,
                SUPABASE_PUBLISHABLE_KEY,
                algorithms=["HS256"],
                audience="authenticated",
                options={"verify_iss": False},
            )
        elif algorithm in {"ES256", "RS256"}:
            if _jwks is None and PyJWKClient is not None:
                _jwks = PyJWKClient(f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json")
            signing_key = _jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=[algorithm],
                audience="authenticated",
                options={"verify_iss": False},
            )
        else:
            raise ValueError("Unsupported token signing algorithm")
        return claims
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Session is invalid or expired. Please sign in again.") from exc


async def require_user(request: Request) -> UserContext:
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Please sign in to continue.")
    token = authorization.split(" ", 1)[1].strip()
    claims = _decode_token(token)
    user_id = claims.get("sub")
    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(status_code=401, detail="Session is invalid or expired. Please sign in again.")
    return UserContext(user_id=user_id, access_token=token)
