import hashlib
from io import BytesIO
import logging
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from PIL import Image, UnidentifiedImageError
from pydantic import HttpUrl
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from auth import Principal, publisher
from store import connect, s3_client, save_media


router = APIRouter()
logger = logging.getLogger(__name__)
MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 32_000_000
FORMATS = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
    "AVIF": ("avif", "image/avif"),
}
MEDIA_TYPES = {"application/octet-stream", *(content_type for _, content_type in FORMATS.values())}
PHOTO_FIELDS = "id, kind, source, status, size_bytes, sha256, content_type, uploaded_by, uploaded_at"


def target_snapshot(row_id):
    with connect() as connection:
        row = connection.execute(
            "SELECT snapshot_id FROM search_results WHERE legacy_row_id = %s OR (legacy_row_id IS NULL AND id = %s)",
            (row_id, row_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Unknown row")
    if row["snapshot_id"] is None:
        raise HTTPException(409, "This row does not have a captured card to attach a photo to")
    return row["snapshot_id"]


async def read_photo(request):
    length = request.headers.get("content-length")
    if length is not None and int(length) > MAX_BYTES:
        raise HTTPException(413, "Photo exceeds the 20 MiB limit")
    body = BytesIO()
    try:
        async for chunk in request.stream():
            if body.tell() + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "Photo exceeds the 20 MiB limit")
            body.write(chunk)
    except ClientDisconnect as error:
        raise HTTPException(400, "Upload disconnected") from error
    if not body.tell():
        raise HTTPException(400, "Send the image file as the request body")
    return body.getvalue()


def inspect_photo(body):
    try:
        with Image.open(BytesIO(body), formats=list(FORMATS)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(413, "Photo exceeds the 32 megapixel limit")
            image.load()
            return FORMATS[image.format]
    except Image.DecompressionBombError as error:
        raise HTTPException(413, "Photo exceeds the 32 megapixel limit") from error
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise HTTPException(415, "Send a valid JPEG, PNG, WebP or AVIF image") from error


def attach_photo(snapshot, body, declared_type, source, subject):
    extension, content_type = inspect_photo(body)
    if declared_type not in {"application/octet-stream", content_type}:
        raise HTTPException(415, "Content-Type does not match the image")
    checksum = hashlib.sha256(body).hexdigest()
    asset_id = "photo:" + hashlib.sha256(f"{snapshot}:{checksum}".encode()).hexdigest()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO media_assets
                (id, snapshot_id, kind, source, sha256, size_bytes, content_type, uploaded_by)
            VALUES (%s, %s, 'photo', %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            """,
            (asset_id, snapshot, source, checksum, len(body), content_type, subject),
        )
        asset = connection.execute(
            f"SELECT {PHOTO_FIELDS} FROM media_assets WHERE id = %s", (asset_id,),
        ).fetchone()
    if asset["status"] == "ready":
        return asset, False

    try:
        bucket, key, _, _ = save_media(
            s3_client(), body, directory="photos", extension=extension, content_type=content_type,
            checksum=checksum,
        )
    except (BotoCoreError, ClientError, ValueError) as error:
        logger.exception("Could not save photo %s", asset_id)
        raise HTTPException(502, "Photo storage is unavailable; retry the same file") from error
    with connect() as connection:
        stored = connection.execute(
            f"""
            UPDATE media_assets
            SET bucket = %s, object_key = %s, uploaded_at = now(), status = 'ready'
            WHERE id = %s AND status = 'pending'
            RETURNING {PHOTO_FIELDS}
            """,
            (bucket, key, asset_id),
        ).fetchone()
        if stored:
            return stored, True
        existing = connection.execute(
            f"SELECT {PHOTO_FIELDS} FROM media_assets WHERE id = %s", (asset_id,),
        ).fetchone()
        return existing, False


@router.post("/v1/cards/{row_id}/photos", status_code=201)
async def upload_photo(
    row_id: str,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(publisher)],
    source_url: Annotated[HttpUrl | None, Header(alias="X-Photo-Source")] = None,
):
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in MEDIA_TYPES:
        raise HTTPException(415, "Send the file directly with its image Content-Type or application/octet-stream")
    snapshot = await run_in_threadpool(target_snapshot, row_id)
    body = await read_photo(request)
    asset, created = await run_in_threadpool(
        attach_photo, snapshot, body, media_type, str(source_url) if source_url else "api-upload",
        principal.subject,
    )
    if not created:
        response.status_code = 200
    return asset
