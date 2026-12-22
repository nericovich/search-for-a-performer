from datetime import timezone
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg import DataError
from psycopg.types.json import Jsonb
from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, JsonValue,
    StrictBool, StringConstraints, ValidationError, model_validator,
)
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from auth import Principal, authorize, publisher
from store import connect


router = APIRouter()
MOSCOW = ZoneInfo("Europe/Moscow")
MAX_CAPTURE_BYTES = 64 * 1024 * 1024
PositiveInt = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
TopPosition = Annotated[int, Field(strict=True, ge=1, le=5)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
HTML = Annotated[str, Field(min_length=1)]


def invalid_json_constant(value):
    raise ValueError(f"{value} is not valid JSON")


def raw_json(value):
    try:
        json.loads(value, parse_constant=invalid_json_constant)
    except (ValueError, RecursionError) as error:
        raise ValueError("Provide the original JSON document as a string") from error
    return value


JSONDocument = Annotated[str, AfterValidator(raw_json)]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class CardSnapshot(StrictInput):
    collected_at: AwareDatetime | None = None
    provider_id: ShortText | None = None
    html: HTML
    json_text: JSONDocument


class Impression(StrictInput):
    position: PositiveInt
    url: HttpUrl | None = None
    is_ad: StrictBool | None = None
    card: CardSnapshot | None = None

    @model_validator(mode="after")
    def card_requires_url(self):
        if self.card is not None and self.url is None:
            raise ValueError("A captured card requires its result URL")
        return self


class OrganicSlot(StrictInput):
    position: TopPosition
    state: Literal["filled", "empty", "unknown"]
    result_position: PositiveInt | None = None

    @model_validator(mode="after")
    def placed_result(self):
        if (self.state == "filled") != (self.result_position is not None):
            raise ValueError("Only a filled slot must identify a result_position")
        return self


class CaptureInput(StrictInput):
    capture_id: UUID
    batch_id: UUID
    scenario: Annotated[str, Field(pattern=r"^S[0-9]{3}$")]
    scenario_version: PositiveInt = 1
    platform: ShortText
    slice: Literal["Первый", "Повторный"]
    collected_at: AwareDatetime
    entered_query: Annotated[str, Field(max_length=4000)] | None = None
    city: ShortText | None = None
    filters: dict[str, JsonValue] | None = None
    url: HttpUrl | None = None
    status: Literal["ok", "empty", "load_error", "parse_error", "unknown"]
    serp_html: HTML | None = None
    serp_json: JSONDocument | None = None
    results: list[Impression] = Field(default_factory=list, max_length=500)
    organic_top5: list[OrganicSlot] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_positions(self):
        results = {item.position: item for item in self.results}
        if len(results) != len(self.results):
            raise ValueError("Result positions must be unique in a capture")
        if self.status in {"empty", "load_error"} and results:
            raise ValueError("An empty or failed-to-load capture cannot contain observed results")

        used_results = set()
        positions = set()
        for slot in self.organic_top5:
            if slot.position in positions:
                raise ValueError("Organic positions must be unique")
            positions.add(slot.position)
            if self.status == "empty" and slot.state != "empty":
                raise ValueError("All organic slots of a confirmed empty capture must be empty")
            if self.status == "load_error" and slot.state != "unknown":
                raise ValueError("Organic positions are unknown when the capture failed to load")
            if slot.result_position is None:
                continue
            result = results.get(slot.result_position)
            if result is None or result.is_ad is not False:
                raise ValueError("A filled organic slot must point to a confirmed non-ad result")
            if slot.result_position in used_results:
                raise ValueError("A result can occupy only one organic position")
            used_results.add(slot.result_position)
        return self


def save_document(connection, owner, kind, source, body, *, snapshot=False):
    if body is None:
        return
    data = body.encode()
    connection.execute(
        """
        INSERT INTO raw_documents (id, run_id, snapshot_id, kind, source, body, sha256)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (f"{owner}:{kind}", None if snapshot else owner, owner if snapshot else None,
         kind, source, data, hashlib.sha256(data).hexdigest()),
    )


def batch_job(connection, batch_id, payload):
    scenario = connection.execute(
        "SELECT id FROM scenarios WHERE code = %s AND version = %s",
        (payload.scenario, payload.scenario_version),
    ).fetchone()
    if scenario is None:
        raise HTTPException(404, "Unknown scenario or version")
    day = payload.collected_at.astimezone(MOSCOW).date()
    connection.execute(
        """
        INSERT INTO crawl_batches (id, source, collection_date, slice)
        VALUES (%s, 'parser', %s, %s) ON CONFLICT (id) DO NOTHING
        """,
        (batch_id, day, payload.slice),
    )
    existing = connection.execute(
        "SELECT collection_date, slice FROM crawl_batches WHERE id = %s", (batch_id,),
    ).fetchone()
    if existing != {"collection_date": day, "slice": payload.slice}:
        raise HTTPException(409, "Batch ID is already in use for a different date or slice")
    criteria = (batch_id, scenario["id"], payload.platform)
    connection.execute(
        """
        INSERT INTO crawl_jobs (batch_id, scenario_id, platform)
        VALUES (%s, %s, %s) ON CONFLICT (batch_id, scenario_id, platform) DO NOTHING
        """,
        criteria,
    )
    return connection.execute(
        """
        SELECT id FROM crawl_jobs WHERE batch_id = %s AND scenario_id = %s AND platform = %s FOR UPDATE
        """,
        criteria,
    ).fetchone()["id"]


def store_results(connection, run_id, job, payload):
    providers = {}
    external_ids = {item.card.provider_id for item in payload.results if item.card and item.card.provider_id}
    for external_id in sorted(external_ids):
        providers[external_id] = connection.execute(
            """
            INSERT INTO providers (platform, external_id) VALUES (%s, %s)
            ON CONFLICT (platform, external_id) DO UPDATE SET external_id = EXCLUDED.external_id
            RETURNING id
            """,
            (payload.platform, external_id),
        ).fetchone()["id"]
    for impression in payload.results:
        row_id = f"{run_id}:{impression.position}"
        link = str(impression.url) if impression.url else None
        snapshot = None
        if impression.card is not None:
            card = impression.card
            snapshot = row_id
            connection.execute(
                """
                INSERT INTO card_snapshots (id, platform, url, collected_at, provider_id)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (snapshot, payload.platform, link, card.collected_at or payload.collected_at,
                 providers.get(card.provider_id)),
            )
            save_document(connection, snapshot, "html", link, card.html, snapshot=True)
            save_document(connection, snapshot, "parser_json", link, card.json_text, snapshot=True)
        connection.execute(
            """
            INSERT INTO search_results (id, job_id, run_id, snapshot_id, url, actual_position, is_ad)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (row_id, job, run_id, snapshot, link, impression.position, impression.is_ad),
        )

    slots = {slot.position: slot for slot in payload.organic_top5}
    default_state = "empty" if payload.status == "empty" else "unknown"
    for position in range(1, 6):
        slot = slots.get(position)
        result = f"{run_id}:{slot.result_position}" if slot and slot.result_position is not None else None
        connection.execute(
            """
            INSERT INTO organic_top5_slots (run_id, position, state, result_id) VALUES (%s, %s, %s, %s)
            """,
            (run_id, position, slot.state if slot else default_state, result),
        )


def capture_details(connection, run_id):
    capture = connection.execute(
        """
        SELECT r.id AS run_id, b.id AS batch_id, s.code AS scenario, s.version AS scenario_version,
               j.platform, b.collection_date, b.slice, r.status, r.collected_at, r.city, r.entered_query,
               r.filters, r.url, r.submitted_by, coalesce(j.selected_run_id = r.id, false) AS selected
        FROM search_runs r JOIN crawl_jobs j ON j.id = r.job_id
        JOIN scenarios s ON s.id = j.scenario_id JOIN crawl_batches b ON b.id = j.batch_id
        WHERE r.id = %s
        """,
        (run_id,),
    ).fetchone()
    if capture is None:
        raise HTTPException(404, "Unknown capture")
    capture["results"] = connection.execute(
        """
        SELECT coalesce(legacy_row_id, id) AS row_id, actual_position AS position,
               planned_position, url, is_ad, snapshot_id
        FROM search_results WHERE run_id = %s ORDER BY actual_position, planned_position, id
        """,
        (run_id,),
    ).fetchall()
    capture["organic_top5"] = connection.execute(
        """
        SELECT slot.position, slot.state, coalesce(r.legacy_row_id, r.id) AS row_id,
               r.actual_position AS result_position
        FROM organic_top5_slots slot LEFT JOIN search_results r ON r.id = slot.result_id
        WHERE slot.run_id = %s ORDER BY slot.position
        """,
        (run_id,),
    ).fetchall()
    capture["documents"] = connection.execute(
        "SELECT id, kind, source, sha256 FROM raw_documents WHERE run_id = %s ORDER BY kind", (run_id,),
    ).fetchall()
    capture["media"] = connection.execute(
        """
        SELECT id, kind, source, status, size_bytes, sha256, content_type, uploaded_by, uploaded_at
        FROM media_assets WHERE run_id = %s ORDER BY kind, uploaded_at NULLS FIRST, id
        """,
        (run_id,),
    ).fetchall()
    return capture


def digest_capture(payload):
    data = payload.model_dump(mode="json")
    data["collected_at"] = payload.collected_at.astimezone(timezone.utc).isoformat()
    for item, impression in zip(data["results"], payload.results):
        if impression.card and impression.card.collected_at:
            item["card"]["collected_at"] = impression.card.collected_at.astimezone(timezone.utc).isoformat()
    for key in ("results", "organic_top5"):
        data[key].sort(key=lambda row: row["position"])
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def store_capture(payload, subject):
    run_id = f"parser:{payload.capture_id}"
    batch_id = f"parser:{payload.batch_id}"
    try:
        digest = digest_capture(payload)
        with connect() as connection:
            job = batch_job(connection, batch_id, payload)
            source_url = str(payload.url) if payload.url else None
            inserted = connection.execute(
                """
                INSERT INTO search_runs
                    (id, job_id, collected_at, entered_query, filters, url, status, city, submitted_by, ingest_digest)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING RETURNING id
                """,
                (run_id, job, payload.collected_at, payload.entered_query,
                 Jsonb(payload.filters) if payload.filters is not None else None, source_url,
                 payload.status, payload.city, subject, digest),
            ).fetchone()
            if inserted is None:
                stored = connection.execute(
                    "SELECT ingest_digest FROM search_runs WHERE id = %s", (run_id,),
                ).fetchone()
                if stored["ingest_digest"] != digest:
                    raise HTTPException(409, "Capture ID already has a different payload")
                return capture_details(connection, run_id), False

            save_document(connection, run_id, "html", source_url or "parser-api", payload.serp_html)
            save_document(connection, run_id, "parser_json", source_url or "parser-api", payload.serp_json)
            store_results(connection, run_id, job, payload)
            connection.execute(
                """
                UPDATE crawl_jobs AS job
                   SET status = choice.status,
                       selected_run_id = CASE WHEN choice.status IN ('ok', 'empty') THEN choice.id END
                FROM (
                    SELECT id, status FROM search_runs WHERE job_id = %s
                    ORDER BY (status IN ('ok', 'empty')) DESC, collected_at DESC, id DESC LIMIT 1
                ) AS choice
                WHERE job.id = %s
                """,
                (job, job),
            )
            return capture_details(connection, run_id), True
    except (ValueError, DataError) as error:
        raise HTTPException(422, "Capture contains values that cannot be stored") from error


@router.post("/v1/captures", status_code=201)
async def upload_capture(request: Request, response: Response, principal: Annotated[Principal, Depends(publisher)]):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send the capture with application/json")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_CAPTURE_BYTES:
                raise HTTPException(413, "Capture JSON exceeds the 64 MiB limit")
            body.extend(chunk)
    except ClientDisconnect as error:
        raise HTTPException(400, "Upload disconnected") from error
    try:
        payload = CaptureInput.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(422, error.errors(include_url=False, include_context=False, include_input=False)) from error
    result, created = await run_in_threadpool(store_capture, payload, principal.subject)
    if not created:
        response.status_code = 200
    return result


@router.get("/v1/captures/{run_id}", dependencies=[Depends(authorize)])
def get_capture(run_id: str):
    with connect() as connection:
        return capture_details(connection, run_id)
