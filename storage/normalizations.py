import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from psycopg import DataError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from auth import Principal, authorize, publisher
from store import connect


router = APIRouter(prefix="/v1/captures/{run_id}/normalizations")
Version = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]
MAX_BYTES = 64 * 1024 * 1024


def require_capture(connection, run_id):
    row = connection.execute("SELECT id FROM search_runs WHERE id = %s", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Unknown capture")


@router.get("", dependencies=[Depends(authorize)])
def list_normalizations(
    run_id: str,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    with connect() as connection:
        require_capture(connection, run_id)
        return connection.execute(
            """
            SELECT run_id, version, created_by, created_at
            FROM capture_normalizations WHERE run_id = %s
            ORDER BY created_at DESC, version DESC LIMIT %s OFFSET %s
            """,
            (run_id, limit, offset),
        ).fetchall()


@router.get("/{version}", dependencies=[Depends(authorize)])
def get_normalization(run_id: str, version: Version):
    with connect() as connection:
        row = connection.execute(
            "SELECT payload::text AS payload FROM capture_normalizations WHERE run_id = %s AND version = %s",
            (run_id, version),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Unknown normalization")
    return Response(content=row["payload"], media_type="application/json")


def reject_constant(value):
    raise ValueError(f"{value} is not valid JSON")


def store_normalization(run_id, version, body, subject):
    try:
        data = body.decode("utf-8")
        payload = json.loads(data, parse_constant=reject_constant)
    except (ValueError, RecursionError) as error:
        raise HTTPException(422, "Send a valid UTF-8 JSON object or array") from error
    if not isinstance(payload, (dict, list)):
        raise HTTPException(422, "Send a JSON object or array")

    try:
        with connect() as connection:
            require_capture(connection, run_id)
            inserted = connection.execute(
                """
                INSERT INTO capture_normalizations (run_id, version, payload, created_by)
                VALUES (%s, %s, %s::jsonb, %s)
                ON CONFLICT (run_id, version) DO NOTHING RETURNING payload::text AS payload
                """,
                (run_id, version, data, subject),
            ).fetchone()
            if inserted is not None:
                return inserted["payload"], True

            existing = connection.execute(
                """
                SELECT payload::text AS payload, payload = %s::jsonb AS matches
                FROM capture_normalizations WHERE run_id = %s AND version = %s
                """,
                (data, run_id, version),
            ).fetchone()
            if not existing["matches"]:
                raise HTTPException(409, "Normalization version already has a different payload")
            return existing["payload"], False
    except (DataError, ValueError, RecursionError) as error:
        raise HTTPException(422, "Normalization contains values that cannot be stored") from error


@router.put("/{version}", status_code=201)
async def upload_normalization(
    run_id: str,
    version: Version,
    request: Request,
    principal: Annotated[Principal, Depends(publisher)],
):
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "Send the normalization with application/json")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "Normalization JSON exceeds the 64 MiB limit")
            body.extend(chunk)
    except ClientDisconnect as error:
        raise HTTPException(400, "Upload disconnected") from error

    stored, created = await run_in_threadpool(store_normalization, run_id, version, body, principal.subject)
    return Response(content=stored, status_code=201 if created else 200, media_type="application/json")
