"""Экспорт обезличенных входов из локального кеша API. Сетевые ключи не нужны."""

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agreed_report import analyze
from api_report import BOOK


def lines(path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def export(cache, metadata, target):
    _, plan, _, _, _ = analyze(BOOK)
    target.mkdir(parents=True, exist_ok=True)
    records = {x["row_id"]: x for x in json.loads((cache / "cards.json").read_text()) if x["url"]}
    runs = {x["run_id"]: x for x in lines(metadata)}
    versions, sellers = {}, {}
    for key, version, fresh, ids in lines(cache / "versions.jsonl"):
        if not fresh:
            raise ValueError(f"Версия нормализации изменилась: {key}")
        versions[key] = version
        sellers.update(ids)
    grades, ranked = {}, {}
    for item in lines(cache / "scores.jsonl"):
        if item["kind"] == "grade":
            grades[item["row_id"]] = item
        else:
            (ranked[item["run"]],) = item["results"]
    if grades.keys() != records.keys() or not (ranked.keys() == runs.keys() == versions.keys()):
        raise ValueError("Неполный кеш")
    tokens = defaultdict(dict)
    with (target / "cards.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "row_id",
                "scenario",
                "platform",
                "performer",
                "service",
                "condition",
                "revision",
                "method",
                "term",
            ]
        )
        for key, card in sorted(records.items()):
            g = grades[key]
            p, sid = card["platform"], card["scenario"]
            if (g["query"], g["constraint"]) != (plan[sid]["Текст запроса"], plan[sid]["Условие"]):
                raise ValueError(key)
            url = urlparse(card["url"])
            fields = parse_qs(url.query)
            term = fields.get("searchTerm", [""])[0]
            term_state = (
                ("same" if term.strip().lower() == g["query"].strip().lower() else "other")
                if term
                else ""
            )
            provider = None
            if p == "Профи.ру":
                provider = fields.get("profileId", [None])[0]
            elif p == "Яндекс Исполнители":
                m = re.fullmatch(r"/profile/[^/]+-(\d+)/?", url.path)
                provider = m[1] if m else None
            elif p == "Авито Услуги":
                provider = sellers.get(key)
            anon = tokens[p].setdefault(str(provider), len(tokens[p]) + 1) if provider else ""
            if "qwen3.5:9b" not in g["note"].lower():
                raise ValueError("Неизвестный источник оценок")
            writer.writerow(
                [
                    key,
                    sid,
                    p,
                    anon,
                    g["service"],
                    g["condition"],
                    g["version"],
                    "hybrid" if g["note"].startswith("Гибрид") else "auto",
                    term_state,
                ]
            )
    with (target / "runs.jsonl").open("w", encoding="utf-8") as f:
        for key, row in sorted(runs.items()):
            sr = ranked[key]
            if (
                sr["collection_id"],
                sr["platform"],
                sr["scenario_id"],
                sr["status"],
                sr["entered_query"],
            ) != (key, row["platform"], row["scenario"], row["status"], row["entered_query"]):
                raise ValueError(key)
            slots = [
                s["row_id"] if s["state"] == "filled" else s["state"] for s in sr["organic_top5"]
            ]
            record = {**row, "organic_top5": slots, "normalization": versions[key]}
            print(json.dumps(record, ensure_ascii=False, separators=(",", ":")), file=f)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["cache", "metadata", "output"]:
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    export(args.cache, args.metadata, args.output)
