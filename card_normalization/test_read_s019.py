"""Adapter contract test. Capture metadata is synthetic; documents come from the specified archive."""
import argparse
import json
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote

from read_s019 import CONTEXT, TARGET, finish, prepare


def check(binary, archive, metadata, previous, work):
    ids = [f"S019-1-1-{i}" for i in range(1, 6)]
    run = "fixture:S019"
    # Deliberately different from the spreadsheet, including a missing position and ad status.
    positions = [3, 5, None, 2, 1]
    ads = [False, True, None, None, False]
    summary = dict(CONTEXT, run_id=run, status="ok")
    def get(path):
        prefix, _, key = unquote(path).rpartition("/")
        if path.startswith("/v1/captures?"):
            return json.dumps({"items": [dict(summary, run_id="other", platform="Авито Услуги"), summary]}).encode()
        if path == "/v1/captures/fixture%3AS019":
            return json.dumps(dict(summary, organic_top5=[dict(position=i, state="filled" if i == 1 else "empty" if i == 5 else "unknown", row_id=ids[0] if i == 1 else None, result_position=3 if i == 1 else None) for i in range(1,6)], results=[
                dict(row_id=row, position=pos, is_ad=ad) for row, pos, ad in zip(ids, positions, ads, strict=True)])).encode()
        if prefix == "/v1/cards" and key in ids:
            return json.dumps(dict(legacy_row_id=key, documents=[
                dict(id=key + "." + ext, kind="card_" + ext) for ext in ("json", "html")])).encode()
        if prefix == "/v1/documents" and key.rsplit(".", 1)[0] in ids:
            return (archive / "cards" / key).read_bytes()
        raise AssertionError(path)
    report = prepare(get, metadata, work)
    assert report["cards_received"] == 5 and not report["missing_documents"]
    result = work / "result"
    bundle = finish(binary, work, report)
    search, = bundle["reports"]["search_results.jsonl"]
    assert [s["state"] for s in search["organic_top5"]] == ["filled", "unknown", "unknown", "unknown", "empty"]
    assert search["organic_top5"][0]["row_id"] == ids[0] and search["top5_state"] == "partial"
    rows = {r["row_id"]: r for r in map(json.loads, (result/"cards.jsonl").read_text().splitlines())}
    assert set(rows) == set(ids)
    old = {r["row_id"]: r for r in map(json.loads, previous.read_text().splitlines())}
    for key, pos, ad in zip(ids, positions, ads, strict=True):
        row = rows[key]
        for field in ("yandex_service_catalog", "name", "description", "url", "collected_at",
                      "extracted_text", "planned_position"):
            assert row[field] == old[key][field], (key, field)
        assert row["position_in_results"] == pos and row["is_ad"] is ad
        assert row["search_impressions"][0]["collection_id"] == run
    catalog = rows[TARGET]["yandex_service_catalog"]
    washing, = [s for o in catalog["occupations"] for s in o["specializations"]
                if s["name"] == "Ремонт и установка стиральных машин"]
    assert washing["is_able_to_depart"] is None
    assert {"name": "Замена сливного насоса стиральной машины", "is_able_to_depart": None} in washing["services"]
    for ext in ("json", "html"):
        incomplete = work.parent / (work.name + "-missing-" + ext)
        def missing(path, ext=ext):
            if path.endswith(TARGET + "." + ext):
                raise HTTPError(path, 404, "absent", {}, None)
            return get(path)
        partial = prepare(missing, metadata, incomplete)
        assert any(TARGET in reason for reason in partial["missing_documents"])
        try:
            finish(binary, incomplete, partial)
        except (ValueError, subprocess.CalledProcessError):
            pass
        else:
            raise AssertionError("missing required document allowed publication")
    print("Fixture verified: 5 cards, 10 source documents, 5 catalog matches")


def check_avito_badges(binary, metadata, work):
    run_id = "parser:12345678-1234-1234-1234-123456789012"
    results = [
        {"row_id": f"{run_id}:{pos}", "snapshot_id": str(pos), "position": pos,
         "is_ad": False, "url": f"https://www.avito.ru/spb/uslugi/remont_{pos}"}
        for pos in (1, 2, 3)
    ]
    slots = [{"position": i, "state": "filled" if i <= 3 else "unknown",
              "row_id": results[i - 1]["row_id"] if i <= 3 else None,
              "result_position": i if i <= 3 else None} for i in range(1, 6)]
    capture = dict(CONTEXT, platform="Авито Услуги", run_id=run_id, status="ok",
                   organic_top5=slots, results=results, documents=[{"kind": "html", "id": "serp"}])
    serp = "".join(
        f'<div data-item-id="{i}" data-marker="item">'
        + ('<div aria-haspopup="true"><span>Продвинуто</span></div>' if i == 2 else "<a><span>Продвинуто</span></a>")
        + '</div>' for i in (3, 2, 1))
    def get(path):
        key = unquote(path).split("/")[-1]
        if key == "serp":
            return serp.encode()
        if path.startswith("/v1/cards/"):
            record = next(r for r in results if r["row_id"] == key)
            return json.dumps(dict(record, documents=[
                {"kind": "html", "id": key + ".html"}, {"kind": "parser_json", "id": key + ".json"}
            ])).encode()
        if key.endswith(".html"):
            return b"<html></html>"
        record = next(r for r in results if r["row_id"] == key[:-5])
        return json.dumps(dict(record, extracted_text="Текст", collected_at="2026-11-26")).encode()
    summary = prepare(get, metadata, work, capture)
    reports = finish(binary, work, summary, report_progress=False)["reports"]
    search, = reports["search_results.jsonl"]
    assert search["source_organic_top5"] == slots
    assert [slot["state"] for slot in search["organic_top5"]] == ["filled"] + ["unknown"] * 4
    assert search["top5_state"] == "partial"
    assert search["ads"] == []
    assert [(s["ad_label"], s["is_ad"], s["organic_position"]) for s in search["impressions"]] == [
        (None, False, 1), ("Продвинуто", None, None), (None, False, None)]
    card = next(c for c in reports["cards.jsonl"] if c["row_id"] == results[1]["row_id"])
    assert card["ad_label"] == "Продвинуто" and card["is_ad"] is None
    assert card["search_impressions"][0]["organic_position"] is None


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("binary", "archive", "metadata", "previous", "work"):
        p.add_argument(arg, type=Path)
    args = p.parse_args()
    check(**vars(args))
    check_avito_badges(args.binary, args.metadata, args.work.with_name(args.work.name + '-avito'))
