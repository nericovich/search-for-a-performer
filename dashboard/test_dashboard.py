"""Integration test for the XLSX/JSONL to HTML workflow."""
import json
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from openpyxl import Workbook

DASHBOARD = Path(__file__).resolve().parent


def observation(scenario, surface, timing, ids=(), status="ok", date="2026-11-26"):
    tail = "unknown" if status in ("load_error", "parse_error") else "empty"
    return {
        "scenario_id": scenario, "platform": surface, "slice": timing, "status": status,
        "collection_id": f"{scenario}/{surface}/{timing}/{date}", "collected_at": date,
        "organic_top5": [{"state": "filled", "row_id": item} for item in ids]
        + [{"state": tail}] * (5 - len(ids)),
    }


def jsonl(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def main():
    first, second = "Первый", "Повторный"
    a, b = "Профи.ру", "Авито Услуги"
    book = Workbook()
    scenarios = book.active
    scenarios.title = "Сценарии"
    scenarios.append(["ID", "Тип запроса", "Текст запроса", "Условие"])
    scenarios.append(["S001", "С ограничением", "ремонт на дому", "Выезд на дом"])
    scenarios.append(["S002", "Общая услуга", "ремонт", "Без условия"])
    scenarios.append(["S003", "Общая услуга", "установка", "Без условия"])
    markup = book.create_sheet("Разметка")
    markup.append(["ID строки", "ID сценария", "Срез", "Площадка", "URL карточки",
                   "Дата сбора", "Услуга итог", "Условие итог", "Доказательство / заметка"])
    labels = [
        ("r1", "S001", first, a, 2, "Да", "11"),
        ("r2", "S001", first, a, 2, "unknown", "11"),
        ("r3", "S001", first, a, "unknown", "Нет", "22"),
        ("r4", "S001", second, a, 2, "Да", "22"),
        ("r5", "S001", first, b, 0, "Да", "55"),
        ("r6", "S003", first, a, None, None, "33"),
        ("e1", "S002", first, a, None, None, None),
        ("e2", "S002", first, b, None, None, None),
    ]
    cards = []
    for row_id, scenario, timing, platform, service, condition, provider in labels:
        url = f"https://profi.ru/profile?profileId={provider}" if provider else None
        markup.append([row_id, scenario, timing, platform, url, "2026-11-26" if url else None,
                       service, condition, "</script><script>unexpected()</script>"])
        if provider:
            cards.append({"row_id": row_id, "platform": platform,
                          "profile_id": provider if platform == a else None,
                          "seller_id": provider if platform == b else None})
    observations = [
        observation("S001", a, first, ["r1", "r2", "r3"]),
        observation("S001", a, second, ["r4"], date="2026-12-03"),
        observation("S001", b, first, ["r5"]),
        observation("S002", a, first, status="empty"),
        observation("S002", b, first, status="load_error"),
        observation("S003", a, first, ["r6"]),
    ]
    observations[0].update(entered_query=" РЕМОНТ   НА ДОМУ ", city="Санкт-Петербург",
                           filters={"mode": {"district": "Центр", "mobile": True}})
    observations[1].update(entered_query="ремонт на дому", city="санкт-петербург",
                           filters={"mode": {"mobile": True, "district": "Центр"}})
    archive = [
        observations[0], observations[1], observations[3],
        observation("S002", a, second, status="parse_error", date="2026-12-03"),
    ]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        book.save(root / "test.xlsx")
        jsonl(root / "observations.jsonl", observations)
        jsonl(root / "cards.jsonl", cards)
        jsonl(root / "archive.jsonl", archive)
        batch = BytesIO()
        with ZipFile(batch, "w") as archive_zip:
            for card_id in ("r1", "outside"):
                archive_zip.writestr(f"batch/cards/{card_id}.json", json.dumps({
                    "row_id": card_id, "collected_at": "2026-11-26T17:00:00+03:00",
                }))
            archive_zip.writestr("batch/serp/S001_Первый_Профи.ру_20261126_170000.png", b"fixture")
        with ZipFile(root / "evidence.zip", "w") as bundle:
            bundle.writestr("archive/one.zip", batch.getvalue())
            bundle.writestr("archive/two.zip", batch.getvalue())
        (root / "benchmarks.json").write_text(json.dumps([
            {"scope": "Одна дата", "seconds": 0.25, "peak_mib": 8, "source": "Контрольный пример"},
        ]), encoding="utf-8")
        command = [
            "node", str(DASHBOARD / "build.ts"), "--python", sys.executable,
            "--workbook", "test.xlsx", "--observations", "observations.jsonl",
            "--cards", "cards.jsonl", "--archive", "archive.jsonl",
            "--benchmarks", "benchmarks.json", "--evidence-zip", "evidence.zip", "--output", "index.html",
        ]
        def build():
            subprocess.run(command, cwd=root, check=True, capture_output=True)
            html = (root / "index.html").read_text(encoding="utf-8")
            assert "</script><script>unexpected()" not in html
            return html, json.loads(re.search(r"^const data = (.*);$", html, re.MULTILINE)[1])

        _, data = build()
        prof = next(row for row in data["byType"]
                    if row["platform"] == a and row["slice"] == first and row["type"] is None)
        assert {k: data["evidence"][k] for k in (
            "archives", "cards", "snapshots", "dates", "repeated", "outsidePlan",
        )} == {
            "archives": 2, "cards": 1, "snapshots": 1, "dates": ["2026-11-26"],
            "repeated": 1, "outsidePlan": 1,
        }
        assert data["evidence"]["daily"] == [{
            "date": "2026-11-26", "platform": "Профи.ру", "snapshots": 1,
            "cards": 1, "scenarios": 1,
        }]
        assert prof["archiveCards"] == 1 and prof["archiveSnapshots"] == 1
        assert prof["precision"] == [0.1, 0.2] and prof["success"] == [0.5, 0.5]
        assert prof["n"] == 2 and prof["short"] == 2 and prof["empty"] == 1
        assert prof["unknownLabels"] == 2 and prof["pendingLabels"] == 1
        platform = next(row for row in data["platformsCompared"] if row["slice"] == first)
        assert platform["available"] == platform["left"]["n"] == 1
        assert platform["left"]["precision"] == [0.2, 0.4] and platform["right"]["precision"] == [0, 0]
        repeat = next(row for row in data["slicesCompared"] if row["platform"] == a)
        assert repeat["overlap"] == {"value": 0.5, "n": 1}
        assert repeat["right"]["precision"] == [0.2, 0.2]
        oldest, latest = data["mass"]
        assert oldest["meanLength"] == 1.5 and oldest["repeatRate"] == 1 / 3
        assert latest["available"] == 1 and latest["parseErrors"] == 1
        assert latest["overlap"] == {"value": 0.5, "n": 1}
        assert data["benchmarks"][0]["peak_mib"] == 8
        subprocess.run([sys.executable, str(DASHBOARD / "report.py"), str(root / "index.html"),
                        str(root / "report.md")], check=True)
        report = (root / "report.md").read_text(encoding="utf-8")
        assert "10.0%–20.0%" in report and "Профи.ру" in report
        assert "Контрольный пример" in report and "## Сравнение срезов" in report

        # A partially recovered top-5 must not supply confirmed error examples.
        partial = {**observations[0], "organic_top5": [*observations[0]["organic_top5"][:4], {"state": "unknown"}]}
        jsonl(root / "observations.jsonl", [partial, *observations[1:]])
        _, data = build()
        assert not any(row["scenario"] == "S001" and row["platform"] == a
                       and row["slice"] == first for row in data["errors"])

        # A known query mismatch affects relevance and paired comparisons, not availability.
        changed_query = {**observations[2], "entered_query": "ремонт"}
        changed_filters = {**observations[1], "filters": {"mode": {"mobile": False, "district": "Центр"}}}
        jsonl(root / "observations.jsonl", [observations[0], changed_filters, changed_query, *observations[3:]])
        jsonl(root / "archive.jsonl", [archive[0], changed_filters, *archive[2:]])
        _, data = build()
        avito = next(row for row in data["byType"]
                     if row["platform"] == b and row["slice"] == first and row["type"] is None)
        assert avito["available"] == 1 and avito["queryMismatches"] == 1 and avito["n"] == 0
        platform = next(row for row in data["platformsCompared"] if row["slice"] == first)
        assert platform["available"] == 0 and platform["excluded"] == 1
        repeat = next(row for row in data["slicesCompared"] if row["platform"] == a)
        assert repeat["available"] == 0 and repeat["excluded"] == 1 and repeat["overlap"]["n"] == 0
        assert data["mass"][1]["available"] == 1 and data["mass"][1]["overlap"]["n"] == 0

        # Six days, eleven days and missing dates cannot enter the comparison.
        for date in ("2026-12-02", "2026-12-07", None):
            changed_date = {**observations[1], "collected_at": date}
            jsonl(root / "observations.jsonl", [observations[0], changed_date, *observations[2:]])
            _, data = build()
            repeat = next(row for row in data["slicesCompared"] if row["platform"] == a)
            assert repeat["available"] == 0 and repeat["excluded"] == 1 and repeat["overlap"]["n"] == 0

        # Incomplete context cannot establish matching conditions between slices.
        for field in ("entered_query", "city", "filters"):
            incomplete = {**observations[1], field: None}
            jsonl(root / "observations.jsonl", [observations[0], incomplete, *observations[2:]])
            _, data = build()
            repeat = next(row for row in data["slicesCompared"] if row["platform"] == a)
            assert repeat["available"] == 0 and repeat["excluded"] == 1 and repeat["overlap"]["n"] == 0

        # A different recorded city invalidates the pair even when the query matches.
        changed_city = {**observations[1], "city": "Москва"}
        jsonl(root / "observations.jsonl", [observations[0], changed_city, *observations[2:]])
        _, data = build()
        repeat = next(row for row in data["slicesCompared"] if row["platform"] == a)
        assert repeat["available"] == 0 and repeat["excluded"] == 1 and repeat["overlap"]["n"] == 0

        # Only unknown-based matches remain possible; the scenario-level bounds diverge.
        markup.cell(row=2, column=8, value="unknown")
        book.save(root / "test.xlsx")
        jsonl(root / "observations.jsonl", observations)
        html, data = build()
        prof = next(row for row in data["byType"]
                    if row["platform"] == a and row["slice"] == first and row["type"] is None)
        assert prof["precision"] == [0, 0.2] and prof["success"] == [0, 0.5]

        jsonl(root / "observations.jsonl", [*observations, observations[0]])
        failed = subprocess.run(command, cwd=root, capture_output=True, text=True)
        assert failed.returncode == 1 and "повторный ключ" in failed.stderr
        assert (root / "index.html").read_text(encoding="utf-8") == html
    print("Контрольные метрики и сохранение предыдущего отчёта проверены.")


if __name__ == "__main__":
    main()
