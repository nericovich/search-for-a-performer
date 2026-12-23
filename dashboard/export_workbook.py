"""Read the team's workbook without changing formulas or source cells."""
from datetime import datetime
import json
from pathlib import PurePosixPath
import re
import sys
from shutil import copyfileobj
from tempfile import TemporaryFile
from zipfile import ZipFile

from openpyxl import load_workbook


def records(workbook, sheet, key, fields):
    rows = iter(workbook[sheet].values)
    for row in rows:
        if key in row:
            missing = set(fields.values()) - set(row)
            if missing:
                raise ValueError(f"{sheet}: отсутствуют столбцы {sorted(missing)}")
            columns = {name: row.index(header) for name, header in fields.items()}
            break
    else:
        raise ValueError(f"{sheet}: отсутствует заголовок {key}")
    for row in rows:
        if row:
            yield {name: row[i] if i < len(row) else None for name, i in columns.items()}


def inventory(paths, markup):
    """Count saved evidence by plan key, independently of rank and relevance."""
    plan = {row["id"]: row for row in markup}
    snapshot_names = {
        "_".join((row["scenario"], row["slice"], row["platform"])).replace(" ", "_"):
        (row["scenario"], row["slice"], row["platform"])
        for row in markup
    }
    cards, snapshots, dates, outside_plan = set(), set(), set(), set()
    daily_cards, daily_snapshots = set(), set()
    archives = repeated = 0

    def scan(archive):
        nonlocal archives, repeated
        archives += 1
        for member in archive.infolist():
            path = PurePosixPath(member.filename)
            if path.parent.name == "serp" and path.suffix.lower() == ".png" and member.file_size:
                match = re.fullmatch(r"(.+)_([0-9]{8})_([0-9]{6})", path.stem)
                if match and match[1] in snapshot_names:
                    snapshots.add(snapshot_names[match[1]])
                    day = datetime.strptime(match[2], "%Y%m%d").date().isoformat()
                    daily_snapshots.add((day, *snapshot_names[match[1]]))
            if path.parent.name != "cards" or path.suffix.lower() != ".json":
                continue
            with archive.open(member) as stream:
                card = json.load(stream)
            row_id = card.get("row_id")
            if row_id != path.stem:
                raise ValueError(f"{member.filename}: row_id должен совпадать с именем файла")
            if row_id not in plan:
                outside_plan.add(row_id)
                continue
            repeated += int(row_id in cards)
            cards.add(row_id)
            day = datetime.fromisoformat(card["collected_at"].replace("Z", "+00:00")).date().isoformat()
            dates.add(day)
            daily_cards.add((day, plan[row_id]["scenario"], plan[row_id]["slice"], plan[row_id]["platform"], row_id))

    for path in paths:
        with ZipFile(path) as archive:
            batches = [item for item in archive.infolist() if item.filename.lower().endswith(".zip")]
            if not batches:
                scan(archive)
            for batch in batches:
                with archive.open(batch) as source, TemporaryFile() as staging:
                    copyfileobj(source, staging)
                    with ZipFile(staging) as nested:
                        scan(nested)
    return {
        "archives": archives, "cardIds": sorted(cards), "snapshotKeys": sorted(snapshots),
        "dates": sorted(dates), "repeated": repeated, "outsidePlan": len(outside_plan),
        "dailyCards": sorted(daily_cards), "dailySnapshots": sorted(daily_snapshots),
    }


def main():
    workbook = load_workbook(sys.argv[1], read_only=True, data_only=True)
    try:
        scenarios = [item for item in records(workbook, "Сценарии", "Тип запроса", {
            "id": "ID", "type": "Тип запроса", "query": "Текст запроса", "condition": "Условие",
        }) if re.fullmatch(r"S\d+", str(item["id"]))]
        markup = [item for item in records(workbook, "Разметка", "ID строки", {
            "id": "ID строки", "scenario": "ID сценария", "slice": "Срез", "platform": "Площадка",
            "url": "URL карточки", "date": "Дата сбора", "service": "Услуга итог",
            "condition": "Условие итог", "evidence": "Доказательство / заметка",
        }) if re.fullmatch(r"S\d+", str(item["scenario"]))]
        evidence = inventory(sys.argv[2:], markup) if len(sys.argv) > 2 else None
        json.dump({"scenarios": scenarios, "markup": markup, "evidence": evidence},
                  sys.stdout, ensure_ascii=False, default=str)
    finally:
        workbook.close()


if __name__ == "__main__":
    main()
