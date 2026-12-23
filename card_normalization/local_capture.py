"""Convert a local snapshot into normalizer inputs and verify the resulting reports."""

import csv
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from avito_badges import badges_for_results


@dataclass
class CaptureFiles:
    work: Path
    capture: dict
    cards: dict
    missing: list[str]


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False) + "\n", encoding="utf-8")


def prepare_card(source, row, card, destination):
    html = source.work / f"{row}.source.html"
    if html.exists():
        raw = html.read_bytes()
        if not raw.lstrip().startswith(b"<"):
            raise ValueError(f"{row}: expected raw HTML document")
        (destination / f"{row}.html").write_bytes(raw)
    parser_json = source.work / f"{row}.source.json"
    if not parser_json.exists():
        return False
    data = json.loads(parser_json.read_bytes())
    if not isinstance(data, dict) or data.get("row_id", row) != row:
        raise ValueError(f"{row}: parser JSON identity mismatch")
    data["row_id"] = row
    for field in ("url", "collected_at"):
        data.setdefault(field, card.get(field))
    if data["collected_at"] is None:
        data["collected_at"] = source.capture.get("collected_at")
    if not all(
        isinstance(data.get(k), str) and data[k].strip() for k in ("url", "collected_at", "extracted_text")
    ):
        return False
    save_json(destination / f"{row}.json", data)
    return True


def impressions(source):
    capture = source.capture
    badges = {}
    if capture["platform"] == "Авито Услуги" and capture["results"]:
        html = source.work / "search.source.html"
        if html.exists():
            badges = badges_for_results(html.read_bytes(), capture["results"])
        elif any(item.get("is_ad") is False for item in capture["results"]):
            raise ValueError("Missing search HTML for Avito results marked organic")
    shows = []
    for result in capture["results"]:
        api_id = result.get("row_id")
        show = {
            "position_in_results": result.get("position"),
            "is_ad": result.get("is_ad"),
            "ad_label": result.get("ad_label"),
            "row_id": None,
        }
        if api_id in badges and show["ad_label"] != "Реклама":
            show["ad_label"] = badges[api_id]
            show["is_ad"] = None
        if api_id in source.cards and result.get("snapshot_id", True) is not None:
            show["row_id"] = api_id
        shows.append(show)
    return shows


def write_metadata(source, metadata, target):
    capture = source.capture
    scenario = capture["scenario"]
    meta = source.work / "metadata"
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
                writer.writerows(
                    row
                    for row in csv.DictReader(src)
                    if (row["scenario_id"], row["slice"], row["platform"])
                    == (scenario, capture["slice"], capture["platform"])
                )
        else:
            positions = {}
            for result in capture["results"]:
                row = result.get("row_id")
                position = result.get("planned_position")
                if row in source.cards or (row and position is not None):
                    if positions.setdefault(row, position) != position:
                        raise ValueError(f"{row}: conflicting planned positions")
            for row, position in positions.items():
                writer.writerow(
                    {
                        "row_id": row,
                        "scenario_id": scenario,
                        "slice": capture["slice"],
                        "platform": capture["platform"],
                        "planned_position": position,
                    }
                )


def prepare_local(source, metadata, target=None):
    capture, work = source.capture, source.work
    scenario = capture["scenario"]
    if target and target not in source.cards:
        raise ValueError("selected capture did not resolve to target card")
    shows = impressions(source)
    cards = work / "archive" / "cards"
    cards.mkdir(parents=True)
    missing = list(source.missing)
    accepted = 0
    for row, card in source.cards.items():
        if prepare_card(source, row, card, cards):
            accepted += 1
        elif (work / f"{row}.source.json").exists():
            missing.append(f"{row}: unusable parser JSON")
    journal = {
        **{
            k: capture.get(k)
            for k in (
                "status",
                "collected_at",
                "entered_query",
                "city",
                "filters",
                "end_of_results",
                "platform",
                "slice",
            )
        },
        "collection_id": capture["run_id"],
        "scenario_id": scenario,
        "serp_url": capture.get("url"),
        "impressions": shows,
    }
    save_json(work / "journal.jsonl", journal)
    write_metadata(source, metadata, target)
    summary = {
        "run_id": capture["run_id"],
        "impressions": len(shows),
        "cards_received": len(source.cards),
        "usable_parser_documents": accepted,
        "missing_documents": missing,
    }
    if target:
        summary["target_verified"] = target
    save_json(work / "read_summary.json", summary)
    return summary


FILES = ("cards.jsonl", "search_results.jsonl", "missing_first_slice.jsonl")


def canonical(bundle):
    return json.dumps(
        bundle, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def source_slots(capture, cards):
    raw = capture["organic_top5"]
    if sorted(s["position"] for s in raw) != list(range(1, 6)):
        raise ValueError("Expected five source organic slots")
    slots = []
    seen_positions = set()
    for item in sorted(raw, key=lambda s: s["position"]):
        state, pos, row = item["state"], item["result_position"], item["row_id"]
        slot = {"state": state}
        if state == "filled":
            matches = [r for r in capture["results"] if r["row_id"] == row and r["position"] == pos]
            if len(matches) != 1 or matches[0]["is_ad"] is not False or pos in seen_positions or pos is None:
                raise ValueError("Inconsistent source organic slot")
            seen_positions.add(pos)
            slot.update(row_id=row if row in cards else None, position_in_results=pos)
        elif state not in ("unknown", "empty") or row is not None or pos is not None:
            raise ValueError("Invalid source organic slot")
        slots.append(slot)
    return slots


def reconcile_slots(capture, search, cards):
    slots = source_slots(capture, cards)
    promoted_rows = {
        show["row_id"]
        for show in search["impressions"]
        if show.get("ad_label") == "Продвинуто" and capture["platform"] == "Авито Услуги"
    }
    if promoted_rows:
        # Keep a confirmed slot only where the source and the HTML-checked ordering agree.
        for index, (source, checked) in enumerate(zip(slots, search["organic_top5"], strict=True)):
            if source != checked:
                slots[index] = {"state": "unknown"}
    ranks = {
        slot["position_in_results"]: rank for rank, slot in enumerate(slots, 1) if slot["state"] == "filled"
    }
    search["organic_top5"] = slots
    search["source_organic_top5"] = capture["organic_top5"]
    known = sum(s["state"] != "unknown" for s in slots)
    search["top5_state"] = (
        "confirmed" if known == 5 else "partial" if known or search["impressions"] else "unverified"
    )
    for show in search["impressions"] + search["ads"]:
        show["organic_position"] = ranks.get(show["position_in_results"])
    for row, card in cards.items():
        for link in card["search_impressions"]:
            link["organic_position"] = ranks.get(link["position_in_results"])
            if row in promoted_rows:
                card["ad_label"] = link["ad_label"] = "Продвинуто"
                if (
                    card["is_ad"] is not None
                    or link["is_ad"] is not None
                    or link["organic_position"] is not None
                ):
                    raise ValueError("Promoted Avito listing incorrectly classified")


def finish(binary, work, summary, *, report_progress=True):
    result = work / "result"
    command = [
        binary.resolve(),
        work / "archive",
        work / "metadata",
        result,
        work / "journal.jsonl",
        "--api-capture",
    ]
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
    if (
        len(cards) != len(reports["cards.jsonl"])
        or (target and target not in cards)
        or set(cards) != expected
        or len(cards) != summary["cards_received"]
        or summary["missing_documents"]
    ):
        raise ValueError("Incomplete normalized capture; inspect read_summary.json")
    (search,) = reports["search_results.jsonl"]
    if search["collection_id"] != capture["run_id"] or summary["run_id"] != capture["run_id"]:
        raise ValueError("Inconsistent report run_id")
    reconcile_slots(capture, search, cards)
    for name, rows in reports.items():
        (result / name).write_bytes(b"".join(canonical(r) + b"\n" for r in rows))
    summary.update(cards_written=len(cards), png_requested=False)
    save_json(work / "read_summary.json", summary)
    if report_progress:
        print(json.dumps(summary, ensure_ascii=False))
    return {"schema_version": 1, "run_id": capture["run_id"], "reports": reports}
