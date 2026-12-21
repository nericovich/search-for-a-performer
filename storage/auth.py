from dataclasses import dataclass
import hashlib
import os
import secrets
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from store import connect


bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authorize(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
    if credentials is not None:
        token = credentials.credentials
        if secrets.compare_digest(token.encode(), os.environ["API_TOKEN"].encode()):
            return Principal("legacy-reader", "reader")
        if token.startswith("sq_") and len(token) == 46:
            with connect() as connection:
                record = connection.execute(
                    "SELECT subject, role FROM api_tokens WHERE token_digest = %s AND revoked_at IS NULL",
                    (token_digest(token),),
                ).fetchone()
            if record:
                return Principal(record["subject"], record["role"])
    raise HTTPException(401, "Invalid API token", headers={"WWW-Authenticate": "Bearer"})


Participant = Annotated[Principal, Depends(authorize)]


def editor(principal: Participant) -> Principal:
    if principal.role not in {"editor", "publisher"}:
        raise HTTPException(403, "Editing permission required")
    return principal


def publisher(principal: Participant) -> Principal:
    if principal.role != "publisher":
        raise HTTPException(403, "Publishing permission required")
    return principal
