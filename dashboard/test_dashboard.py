"""Integration test for the XLSX/JSONL to HTML workflow."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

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
        (root / "benchmarks.json").write_text(json.dumps([
            {"scope": "Одна дата", "seconds": 0.25, "peak_mib": 8, "source": "Контрольный пример"},
        ]), encoding="utf-8")
        command = [
            "node", str(DASHBOARD / "build.ts"), "--python", sys.executable,
            "--workbook", "test.xlsx", "--observations", "observations.jsonl",
            "--cards", "cards.jsonl", "--archive", "archive.jsonl",
            "--benchmarks", "benchmarks.json", "--output", "index.html",
        ]
        subprocess.run(command, cwd=root, check=True, capture_output=True)
        html = (root / "index.html").read_text(encoding="utf-8")
        assert "</script><script>unexpected()" not in html
        data = json.loads(re.search(r"^const data = (.*);$", html, re.MULTILINE)[1])
        prof = next(row for row in data["byType"]
                    if row["platform"] == a and row["slice"] == first and row["type"] is None)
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

        jsonl(root / "observations.jsonl", [*observations, observations[0]])
        failed = subprocess.run(command, cwd=root, capture_output=True, text=True)
        assert failed.returncode == 1 and "повторный ключ" in failed.stderr
        assert (root / "index.html").read_text(encoding="utf-8") == html
    print("Контрольные метрики и сохранение предыдущего отчёта проверены.")


if __name__ == "__main__":
    main()
