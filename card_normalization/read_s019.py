"""Prepare API captures for normalize_cards and publish their reports."""
import argparse
import hashlib
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import build_opener, HTTPRedirectHandler, Request

from avito_badges import badges_for_results

BASE = os.environ.get("SEARCH_API_BASE", "https://kazeev.ru/search-api").rstrip("/")
TARGET = "S019-1-1-4"
CONTEXT = {"scenario": "S019", "platform": "Яндекс Исполнители", "slice": "Первый"}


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


def select_capture(get):
    offset = 0
    seen = set()
    matches = []
    while True:
        page = json.loads(get(f"/v1/captures?scenario=S019&limit=100&offset={offset}"))
        entries = page if isinstance(page, list) else page["items"] if "items" in page else page["captures"]
        for entry in entries:
            run = entry["run_id"]
            if run is None:
                continue
            if run in seen:
                raise ValueError("duplicate run_id in capture listing")
            seen.add(run)
            if any(k in entry and entry[k] != v for k, v in CONTEXT.items()):
                continue
            detail = json.loads(get("/v1/captures/" + id_path(run)))
            meta = {**entry, **detail.get("capture", {}), **detail}
            if meta["run_id"] != run or not all(meta.get(k) == v for k, v in CONTEXT.items()):
                continue
            if any(TARGET in (r.get("row_id"), r.get("legacy_row_id")) for r in meta["results"]):
                matches.append(meta)
        if len(entries) < 100:
            break
        offset += len(entries)
    if len(matches) != 1:
        raise ValueError(f"expected exactly one matching capture, found {len(matches)}")
    return matches[0]


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False) + "\n", encoding="utf-8")


def prepare(get, metadata, work, capture=None):
    target = TARGET if capture is None else None
    if capture is None:
        capture = select_capture(get)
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
    work.mkdir(parents=True, exist_ok=False)
    cards = work / "archive" / "cards"
    cards.mkdir(parents=True)
    save_json(work / "capture.json", capture)
    badges = {}
    if capture["platform"] == "Авито Услуги" and capture["results"]:
        documents = [doc for doc in capture.get("documents", []) if doc["kind"] in ("html", "serp_html")]
        if len(documents) > 1:
            raise ValueError("Ambiguous Avito search HTML")
        if documents:
            doc = documents[0]
            raw = get("/v1/documents/" + id_path(doc["id"]))
            if doc.get("sha256") and hashlib.sha256(raw).hexdigest() != doc["sha256"]:
                raise ValueError("Avito search HTML checksum mismatch")
            (work / "search.source.html").write_bytes(raw)
            badges = badges_for_results(raw, capture["results"])
        elif any(item.get("is_ad") is False for item in capture["results"]):
            raise ValueError("Missing search HTML for Avito results marked organic")
    shows, missing, accepted, fetched = [], [], set(), {}
    for result in capture["results"]:
        api_id = result.get("row_id")
        show = {"position_in_results": result.get("position"), "is_ad": result.get("is_ad"),
                "ad_label": result.get("ad_label"), "row_id": None}
        if api_id in badges and show["ad_label"] != "Реклама":
            show["ad_label"] = badges[api_id]
            show["is_ad"] = None
        shows.append(show)
        if not api_id or ("snapshot_id" in result and result["snapshot_id"] is None):
            continue
        if api_id in fetched:
            show["row_id"] = fetched[api_id]
            continue
        card = json.loads(get("/v1/cards/" + id_path(api_id)))
        if card.get("run_id", capture["run_id"]) != capture["run_id"] or card.get("snapshot_id") != result.get("snapshot_id"):
            raise ValueError(f"{api_id}: capture/snapshot mismatch")
        row = card.get("legacy_row_id") or card.get("row_id")
        if not isinstance(row, str) or row != api_id or not re.fullmatch(row_pattern, row):
            raise ValueError(f"Unexpected card ID for {api_id}: {row}")
        if result.get("legacy_row_id", row) != row or row in fetched.values():
            raise ValueError(f"ambiguous capture/card association: {row}")
        fetched[api_id] = row
        save_json(work / (row + ".api.json"), card)
        found = set()
        for doc in card["documents"]:
            kind = doc.get("kind", doc.get("document_type"))
            ext = {"html": "html", "card_html": "html", "json": "json", "card_json": "json",
                   "parser_json": "json"}.get(kind)
            if not ext:
                continue
            if ext in found:
                raise ValueError(f"{row}: ambiguous {kind} document")
            doc_id = doc.get("id", doc.get("document_id"))
            try:
                raw = get("/v1/documents/" + id_path(doc_id))
            except HTTPError as exc:
                if exc.code != 404:
                    raise
                missing.append(f"{row}: document {doc_id} returned 404")
                continue
            if doc.get("sha256") and hashlib.sha256(raw).hexdigest() != doc["sha256"]:
                raise ValueError(f"{row}: {kind} document checksum mismatch")
            found.add(ext)
            (work / f"{row}.source.{ext}").write_bytes(raw)
            if ext == "html":
                if not raw.lstrip().startswith(b"<"):
                    raise ValueError(f"{row}: expected raw HTML document")
                (cards / (row + ".html")).write_bytes(raw)
            else:
                data = json.loads(raw)
                if data.get("row_id", row) != row:
                    raise ValueError(f"{row}: parser JSON identity mismatch")
                data["row_id"] = row
                for field in ("url", "collected_at"):
                    if field not in data:
                        data[field] = card.get(field)
                if data["collected_at"] is None:
                    data["collected_at"] = capture.get("collected_at")
                if not all(isinstance(data.get(k), str) and data[k].strip()
                           for k in ("url", "collected_at", "extracted_text")):
                    missing.append(f"{row}: unusable parser JSON")
                    continue
                save_json(cards / (row + ".json"), data)
                accepted.add(row)
        missing.extend(f"{row}: missing {ext}" for ext in sorted({"html", "json"} - found))
        show["row_id"] = row
    if target and target not in fetched.values():
        raise ValueError("selected capture did not resolve to target card")
    journal = {**{k: capture.get(k) for k in ("status", "collected_at", "entered_query", "city",
                                               "filters", "end_of_results", "platform", "slice")},
               "collection_id": capture["run_id"], "scenario_id": scenario, "serp_url": capture.get("url"),
               "impressions": shows}
    save_json(work / "journal.jsonl", journal)
    meta = work / "metadata"
    meta.mkdir()
    with (metadata / "scenarios.csv").open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        rows = [row for row in reader if row["scenario_id"] == scenario]
        if len(rows) != 1:
            raise ValueError(f"Expected one metadata row for {scenario}, found {len(rows)}")
        with (meta / "scenarios.csv").open("w", encoding="utf-8", newline="") as dst:
            writer = csv.DictWriter(dst, fieldnames=reader.fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    with (meta / "markup.csv").open("w", encoding="utf-8", newline="") as dst:
        fields = ("row_id", "scenario_id", "slice", "platform", "planned_position")
        writer = csv.DictWriter(dst, fieldnames=fields)
        writer.writeheader()
        if target:
            with (metadata / "markup.csv").open(encoding="utf-8", newline="") as src:
                writer.writerows(row for row in csv.DictReader(src) if
                                 (row["scenario_id"], row["slice"], row["platform"]) ==
                                 (scenario, capture["slice"], capture["platform"]))
        else:
            for result in capture["results"]:
                row = result.get("row_id")
                position = result.get("planned_position")
                if row in fetched or (row and position is not None):
                    writer.writerow(dict(row_id=row, scenario_id=scenario, slice=capture["slice"],
                                         platform=capture["platform"], planned_position=position))
    summary = {"run_id": capture["run_id"], "impressions": len(shows), "cards_received": len(fetched),
               "usable_parser_documents": len(accepted), "missing_documents": missing}
    if target:
        summary["target_verified"] = target
    save_json(work / "read_summary.json", summary)
    return summary


FILES = ("cards.jsonl", "search_results.jsonl", "missing_first_slice.jsonl")


def canonical(bundle):
    return json.dumps(bundle, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def finish(binary, work, summary, *, report_progress=True):
    result = work / "result"
    command = [binary.resolve(), work / "archive", work / "metadata", result,
               work / "journal.jsonl", "--api-capture"]
    if report_progress:
        subprocess.run(command, check=True)
    else:
        with (work / "normalize.log").open("w", encoding="utf-8") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    capture = json.loads((work / "capture.json").read_bytes())
    reports = {name: list(map(json.loads, (result / name).read_bytes().splitlines())) for name in FILES}
    cards = {r["row_id"]: r for r in reports["cards.jsonl"]}
    expected = {p.stem for p in (work / "archive/cards").glob("*.json")}
    target = summary.get("target_verified")
    if ((target and target not in cards) or set(cards) != expected or
            len(cards) != summary["cards_received"] or summary["missing_documents"]):
        raise ValueError("Incomplete normalized capture; inspect read_summary.json")
    search, = reports["search_results.jsonl"]
    raw = capture["organic_top5"]
    if sorted(s["position"] for s in raw) != list(range(1, 6)):
        raise ValueError("Expected five source organic slots")
    ranks, slots = {}, []
    for item in sorted(raw, key=lambda s: s["position"]):
        state, pos, row = item["state"], item["result_position"], item["row_id"]
        slot = {"state": state}
        if state == "filled":
            matches = [r for r in capture["results"] if r["row_id"] == row and r["position"] == pos]
            if len(matches) != 1 or matches[0]["is_ad"] is True or row in ranks:
                raise ValueError("Inconsistent source organic slot")
            ranks[row] = item["position"]
            slot.update(row_id=row if row in cards else None, position_in_results=pos)
        elif state not in ("unknown", "empty") or row is not None or pos is not None:
            raise ValueError("Invalid source organic slot")
        slots.append(slot)
    promoted_rows = {show["row_id"] for show in search["impressions"]
                     if show.get("ad_label") == "Продвинуто" and capture["platform"] == "Авито Услуги"}
    if promoted_rows:
        # Keep a confirmed slot only where the source and the HTML-checked ordering agree.
        for index, (source, checked) in enumerate(zip(slots, search["organic_top5"])):
            if source != checked:
                slots[index] = {"state": "unknown"}
        ranks = {slot["row_id"]: rank for rank, slot in enumerate(slots, 1)
                 if slot["state"] == "filled" and slot["row_id"] is not None}
    search["organic_top5"] = slots
    search["source_organic_top5"] = raw
    known = sum(s["state"] != "unknown" for s in slots)
    search["top5_state"] = "confirmed" if known == 5 else "partial" if known or search["impressions"] else "unverified"
    for show in search["impressions"] + search["ads"]:
        show["organic_position"] = ranks.get(show.get("row_id"))
        if show["row_id"] is None and show["position_in_results"] is not None:
            show["organic_position"] = next((i for i, s in enumerate(slots, 1)
                                            if s.get("position_in_results") == show["position_in_results"]), None)
    for row, card in cards.items():
        for link in card["search_impressions"]:
            link["organic_position"] = ranks.get(row)
            if row in promoted_rows:
                card["ad_label"] = link["ad_label"] = "Продвинуто"
                if card["is_ad"] is not None or link["is_ad"] is not None or link["organic_position"] is not None:
                    raise ValueError("Promoted Avito listing incorrectly classified")
    for name, rows in reports.items():
        (result / name).write_bytes(b"".join(canonical(r) + b"\n" for r in rows))
    summary.update(cards_written=len(cards), png_requested=False)
    save_json(work / "read_summary.json", summary)
    if report_progress:
        print(json.dumps(summary, ensure_ascii=False))
    return {"schema_version": 1, "run_id": capture["run_id"], "reports": reports}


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("binary", type=Path)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("new_run_directory", type=Path)
    args = parser.parse_args()
    token = os.environ.get("API_TOKEN")
    if not token:
        parser.exit(2, "API_TOKEN is missing; no API requests made\n")
    work = args.new_run_directory
    summary = prepare(api_reader(token), args.metadata, work)
    bundle = finish(args.binary, work, summary)
    if args.publish:
        token = os.environ.get("PUBLISHER_TOKEN")
        if not token:
            raise ValueError("PUBLISHER_TOKEN is required for publication")
        print(publish(bundle, token))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"read_s019: {exc}")
