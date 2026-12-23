from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import Response

from auth import Participant, authorize
from captures import router as captures_router
from normalizations import router as normalizations_router
from photos import router as photos_router
from revisions import published_revision, router as revisions_router
from store import connect, inventory, s3_client

app = FastAPI(title="Search Quality Archive", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(revisions_router)
app.include_router(photos_router)
app.include_router(captures_router)
app.include_router(normalizations_router)


@app.get("/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1 FROM scenarios LIMIT 1")
        connection.execute("SELECT 1 FROM api_tokens LIMIT 1")
        connection.execute("SELECT 1 FROM card_revisions LIMIT 1")
        connection.execute("SELECT content_type, uploaded_by, uploaded_at FROM media_assets LIMIT 1")
        connection.execute("SELECT ingest_digest FROM search_runs LIMIT 1")
        connection.execute("SELECT 1 FROM capture_normalizations LIMIT 1")
    return {"status": "ok"}


@app.get("/v1/me")
def me(principal: Participant):
    return {"subject": principal.subject, "role": principal.role}


@app.get("/v1/inventory", dependencies=[Depends(authorize)])
def get_inventory():
    with connect() as connection:
        return inventory(connection)


@app.get("/v1/captures", dependencies=[Depends(authorize)])
def list_captures(
    scenario: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    with connect() as connection:
        return connection.execute(
            """
            SELECT s.code AS scenario, s.version AS scenario_version, j.platform, b.collection_date,
                   b.slice, j.status AS job_status, r.id AS run_id, r.collected_at, r.status
            FROM crawl_jobs j
            JOIN scenarios s ON s.id = j.scenario_id
            JOIN crawl_batches b ON b.id = j.batch_id
            LEFT JOIN search_runs r ON r.job_id = j.id
            WHERE (%s::text IS NULL OR s.code = %s)
            ORDER BY b.collection_date, s.code, j.platform, r.collected_at, r.id
            LIMIT %s OFFSET %s
            """,
            (scenario, scenario, limit, offset),
        ).fetchall()


@app.get("/v1/cards", dependencies=[Depends(authorize)])
def list_cards(
    scenario: str | None = None,
    collection_date: date | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    with connect() as connection:
        return connection.execute(
            """
            SELECT coalesce(r.legacy_row_id, r.id) AS row_id, s.code AS scenario, j.platform, b.collection_date,
                   b.slice, r.planned_position, r.actual_position, r.run_id, r.url
            FROM search_results r
            JOIN crawl_jobs j ON j.id = r.job_id
            JOIN scenarios s ON s.id = j.scenario_id
            JOIN crawl_batches b ON b.id = j.batch_id
            WHERE (%s::text IS NULL OR s.code = %s)
              AND (%s::date IS NULL OR b.collection_date = %s)
            ORDER BY b.collection_date, s.code, j.platform, coalesce(r.actual_position, r.planned_position), r.id
            LIMIT %s OFFSET %s
            """,
            (scenario, scenario, collection_date, collection_date, limit, offset),
        ).fetchall()


@app.get("/v1/cards/{row_id}", dependencies=[Depends(authorize)])
def get_card(row_id: str):
    with connect() as connection:
        row = connection.execute(
            """
            SELECT r.id AS result_id, coalesce(r.legacy_row_id, r.id) AS row_id, r.legacy_row_id,
                   r.url, r.snapshot_id, r.planned_position, r.actual_position,
                   r.is_ad, r.run_id, s.code AS scenario, s.query, s.constraint_text, j.platform,
                   b.collection_date, b.slice
            FROM search_results r
            JOIN crawl_jobs j ON j.id = r.job_id
            JOIN scenarios s ON s.id = j.scenario_id
            JOIN crawl_batches b ON b.id = j.batch_id
            WHERE r.legacy_row_id = %s OR (r.legacy_row_id IS NULL AND r.id = %s)
            """,
            (row_id, row_id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown row")
        row["published_revision"] = published_revision(connection, row.pop("result_id"))
        row["documents"] = connection.execute(
            "SELECT id, kind, source, sha256 FROM raw_documents WHERE snapshot_id = %s ORDER BY kind",
            (row["snapshot_id"],),
        ).fetchall()
        row["media"] = connection.execute(
            """
            SELECT id, kind, source, status, size_bytes, sha256,
                   content_type, uploaded_by, uploaded_at
            FROM media_assets WHERE snapshot_id = %s OR run_id = %s
            ORDER BY kind, uploaded_at NULLS FIRST, id
            """,
            (row["snapshot_id"], row["run_id"]),
        ).fetchall()
        return row


@app.get("/v1/documents/{document_id}", dependencies=[Depends(authorize)])
def get_document(document_id: str):
    with connect() as connection:
        row = connection.execute(
            "SELECT body, kind FROM raw_documents WHERE id = %s", (document_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Unknown document")
    media_type = "text/plain" if row["kind"] == "html" else "application/json"
    return Response(
        content=bytes(row["body"]), media_type=media_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@app.get("/v1/media/{asset_id}", dependencies=[Depends(authorize)])
def get_media(asset_id: str):
    with connect() as connection:
        row = connection.execute(
            "SELECT bucket, object_key, status FROM media_assets WHERE id = %s", (asset_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Unknown media")
    if row["status"] != "ready":
        raise HTTPException(409, "Media upload pending")
    url = s3_client().generate_presigned_url(
        "get_object", Params={"Bucket": row["bucket"], "Key": row["object_key"]}, ExpiresIn=300,
    )
    return {"url": url, "expires_in": 300}
