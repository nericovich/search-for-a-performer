"""Read the team's workbook without changing formulas or source cells."""
import json
import re
import sys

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
        yield {name: row[i] for name, i in columns.items()}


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
        json.dump({"scenarios": scenarios, "markup": markup}, sys.stdout, ensure_ascii=False, default=str)
    finally:
        workbook.close()


if __name__ == "__main__":
    main()
