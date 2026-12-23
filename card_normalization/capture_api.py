"""API access and source downloads. Never interpret HTML or run the normalizer here."""

import hashlib
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from local_capture import CaptureFiles, canonical, save_json

BASE = os.environ.get("SEARCH_API_BASE", "https://kazeev.ru/search-api").rstrip("/")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api_reader(token):
    opener = build_opener(NoRedirect())

    def get(path):
        request = Request(BASE + path, headers={"Authorization": "Bearer " + token})
        with opener.open(request, timeout=30) as response:
            return response.read()

    return get


def id_path(value):
    if not isinstance(value, (str, int)) or not str(value) or str(value) in (".", ".."):
        raise ValueError("invalid API identifier")
    return quote(str(value), safe="")


def list_captures(get, scenario=None):
    entries = {}
    offset = 0
    prefix = f"scenario={quote(scenario, safe='')}&" if scenario else ""
    while True:
        page = json.loads(get(f"/v1/captures?{prefix}limit=100&offset={offset}"))
        rows = page if isinstance(page, list) else page.get("items", page.get("captures"))
        if not isinstance(rows, list):
            raise ValueError("Invalid capture index")
        for entry in rows:
            run_id = entry["run_id"]
            if not run_id or run_id in entries:
                raise ValueError("Missing or repeated run_id in capture index")
            entries[run_id] = entry
        if len(rows) < 100:
            return entries
        offset += len(rows)


def fetch_capture(get, run_id):
    detail = json.loads(get("/v1/captures/" + id_path(run_id)))
    capture = {**detail.get("capture", {}), **detail}
    if capture["run_id"] != run_id:
        raise ValueError("Unexpected capture ID")
    return capture


def checked_document(get, doc):
    key = doc.get("id", doc.get("document_id"))
    raw = get("/v1/documents/" + id_path(key))
    if doc.get("sha256") and hashlib.sha256(raw).hexdigest() != doc["sha256"]:
        raise ValueError(f"Document {key}: checksum mismatch")
    return raw


def download_card(get, work, row, card, missing):
    extensions = {
        "html": "html",
        "card_html": "html",
        "json": "json",
        "card_json": "json",
        "parser_json": "json",
    }
    seen = set()
    for doc in card["documents"]:
        kind = doc.get("kind", doc.get("document_type"))
        ext = extensions.get(kind)
        if not ext:
            continue
        if ext in seen:
            raise ValueError(f"{row}: ambiguous {kind} document")
        seen.add(ext)
        try:
            raw = checked_document(get, doc)
        except HTTPError as exc:
            if exc.code != 404:
                raise
            exc.close()
            missing.append(f"{row}: {kind} returned 404")
            continue
        (work / f"{row}.source.{ext}").write_bytes(raw)
    missing.extend(f"{row}: missing {ext}" for ext in sorted({"html", "json"} - seen))


def card_id_pattern(capture):
    scenario = capture["scenario"]
    if not isinstance(scenario, str) or not re.fullmatch(r"S[0-9]+", scenario):
        raise ValueError("Invalid scenario code")
    run_id = capture["run_id"]
    if run_id.startswith("parser:"):
        if not re.fullmatch(r"parser:[0-9a-fA-F-]{36}", run_id):
            raise ValueError("Invalid parser capture ID")
        row_pattern = re.escape(run_id) + r":[1-9][0-9]*"
    else:
        row_pattern = scenario + r"-[1-9][0-9]*-[1-9][0-9]*-[1-9][0-9]*"
    return re.compile(row_pattern)


def download_capture(get, capture, work):
    pattern = card_id_pattern(capture)
    work.mkdir(parents=True, exist_ok=False)
    save_json(work / "capture.json", capture)
    if capture["platform"] == "Авито Услуги" and capture["results"]:
        documents = [doc for doc in capture.get("documents", []) if doc["kind"] in ("html", "serp_html")]
        if len(documents) > 1:
            raise ValueError("Ambiguous Avito search HTML")
        if documents:
            (work / "search.source.html").write_bytes(checked_document(get, documents[0]))

    cards, missing = {}, []
    for result in capture["results"]:
        row = result.get("row_id")
        if result.get("snapshot_id", True) is None:
            continue
        if not row and not result.get("snapshot_id"):
            continue
        if not isinstance(row, str) or not pattern.fullmatch(row) or result.get("legacy_row_id", row) != row:
            raise ValueError(f"Unexpected card ID: {row}")
        if row in cards:
            if cards[row].get("snapshot_id") != result.get("snapshot_id"):
                raise ValueError(f"{row}: conflicting snapshots")
            continue
        card = json.loads(get("/v1/cards/" + id_path(row)))
        if (
            card.get("run_id", capture["run_id"]) != capture["run_id"]
            or card.get("snapshot_id") != result.get("snapshot_id")
            or (card.get("legacy_row_id") or card.get("row_id")) != row
        ):
            raise ValueError(f"{row}: capture/card/snapshot mismatch")
        cards[row] = card
        save_json(work / f"{row}.api.json", card)
        download_card(get, work, row, card, missing)
    return CaptureFiles(work, capture, cards, missing)


def publish(bundle, token):
    body = canonical(bundle)
    digest = hashlib.sha256(body).hexdigest()
    url = BASE + "/v1/captures/" + id_path(bundle["run_id"]) + "/normalizations/" + digest
    opener = build_opener(NoRedirect())
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    with opener.open(Request(url, data=body, method="PUT", headers=headers), timeout=90) as response:
        response.read()
    with opener.open(Request(url, headers=headers), timeout=90) as response:
        if canonical(json.load(response)) != body:
            raise ValueError("Published normalization differs from local JSONL")
    return digest
