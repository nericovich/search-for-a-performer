from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, model_validator

from auth import Participant, Principal, editor, publisher
from store import connect


router = APIRouter()
Editor = Annotated[Principal, Depends(editor)]
Publisher = Annotated[Principal, Depends(publisher)]
ShortText = Annotated[str, Field(max_length=1000)]
LongText = Annotated[str, Field(max_length=60000)]
EditVersion = Annotated[int, Field(strict=True, ge=1)]
ServiceGrade = Annotated[int, Field(strict=True, ge=0, le=2)] | Literal["unknown"]


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: AnyHttpUrl | None = None
    title: ShortText | None = None
    description: LongText | None = None
    normalized_text: LongText | None = None
    service_grade: ServiceGrade | None = None
    condition_grade: Literal["yes", "no", "unknown"] | None = None
    evidence: LongText | None = None
    note: ShortText | None = None

    @model_validator(mode="after")
    def require_changes(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update")
        return self

    def as_json(self):
        return self.model_dump(mode="json", exclude_unset=True)


class DraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: Changes
    draft_id: UUID = Field(default_factory=uuid4)


class PublishInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edit_version: EditVersion


class DraftPatch(PublishInput):
    changes: Changes


def published_revision(connection, result_id):
    return connection.execute(
        """
        SELECT * FROM card_revisions
        WHERE result_id = %s AND publication_version IS NOT NULL
        ORDER BY publication_version DESC LIMIT 1
        """,
        (result_id,),
    ).fetchone()


def get_result(connection, row_id):
    result = connection.execute(
        "SELECT id FROM search_results WHERE legacy_row_id = %s OR (legacy_row_id IS NULL AND id = %s)",
        (row_id, row_id),
    ).fetchone()
    if result is None:
        raise HTTPException(404, "Unknown row")
    return result["id"]


def accessible_draft(connection, draft_id, principal, *, lock=False):
    query = "SELECT * FROM card_revisions WHERE id = %s"
    if lock:
        query += " FOR UPDATE"
    draft = connection.execute(query, (draft_id,)).fetchone()
    if draft is None or (
        draft["created_by"] != principal.subject
        and principal.role != "publisher"
        and draft["published_at"] is None
    ):
        raise HTTPException(404, "Unknown draft")
    return draft


def require_version(draft, version):
    if draft["edit_version"] != version:
        raise HTTPException(409, "Draft changed; reload it and retry with its current edit_version")


@router.get("/v1/cards/{row_id}/revisions")
def list_revisions(
    row_id: str,
    principal: Participant,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    with connect() as connection:
        result_id = get_result(connection, row_id)
        return connection.execute(
            """
            SELECT * FROM card_revisions
            WHERE result_id = %s AND (
                publication_version IS NOT NULL OR created_by = %s OR %s
            )
            ORDER BY created_at DESC, id
            LIMIT %s OFFSET %s
            """,
            (result_id, principal.subject, principal.role == "publisher", limit, offset),
        ).fetchall()


@router.post("/v1/cards/{row_id}/drafts", status_code=201)
def create_draft(row_id: str, payload: DraftInput, principal: Editor):
    with connect() as connection:
        result_id = get_result(connection, row_id)
        previous = published_revision(connection, result_id)
        data = {} if previous is None else dict(previous["data"])
        data.update(payload.changes.as_json())
        draft = connection.execute(
            """
            INSERT INTO card_revisions (id, result_id, base_id, data, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING
            RETURNING *
            """,
            (payload.draft_id, result_id, previous["id"] if previous else None, Jsonb(data),
             principal.subject, principal.subject),
        ).fetchone()
        if draft is None:
            draft = accessible_draft(connection, payload.draft_id, principal)
            if draft["result_id"] != result_id or draft["created_by"] != principal.subject:
                raise HTTPException(409, "This draft ID is already in use")
        return draft


@router.get("/v1/drafts/{draft_id}")
def get_draft(draft_id: UUID, principal: Participant):
    with connect() as connection:
        return accessible_draft(connection, draft_id, principal)


@router.patch("/v1/drafts/{draft_id}")
def edit_draft(draft_id: UUID, payload: DraftPatch, principal: Editor):
    with connect() as connection:
        draft = accessible_draft(connection, draft_id, principal, lock=True)
        if draft["published_at"] is not None:
            raise HTTPException(409, "Published revisions are immutable")
        require_version(draft, payload.edit_version)
        data = dict(draft["data"])
        data.update(payload.changes.as_json())
        return connection.execute(
            """
            UPDATE card_revisions
            SET data = %s, edit_version = edit_version + 1, updated_by = %s, updated_at = clock_timestamp()
            WHERE id = %s RETURNING *
            """,
            (Jsonb(data), principal.subject, draft_id),
        ).fetchone()


@router.post("/v1/drafts/{draft_id}/publish")
def publish_draft(draft_id: UUID, payload: PublishInput, principal: Publisher):
    with connect() as connection:
        draft = accessible_draft(connection, draft_id, principal, lock=True)
        require_version(draft, payload.edit_version)
        if draft["published_at"] is not None:
            return draft
        connection.execute("SELECT id FROM search_results WHERE id = %s FOR UPDATE", (draft["result_id"],))
        prior = published_revision(connection, draft["result_id"])
        if draft["base_id"] != (prior["id"] if prior else None):
            raise HTTPException(409, "A newer revision was published; create a draft from the latest revision")
        version = prior["publication_version"] + 1 if prior else 1
        return connection.execute(
            """
            UPDATE card_revisions
            SET published_at = clock_timestamp(), published_by = %s, publication_version = %s
            WHERE id = %s RETURNING *
            """,
            (principal.subject, version, draft_id),
        ).fetchone()
