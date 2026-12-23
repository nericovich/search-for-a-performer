"""Export the two keyed projections used by the C++ normalizer."""
import argparse
import csv
from pathlib import Path

from openpyxl import load_workbook


def export_sheet(sheet, fields, destination):
    rows = sheet.values
    for row in rows:
        if all(name in row for name in fields):
            if any(row.count(name) != 1 for name in fields):
                raise ValueError(f"{sheet.title}: неоднозначный заголовок")
            indices = [row.index(name) for name in fields]
            break
    else:
        raise ValueError(f"{sheet.title}: отсутствуют заголовки {list(fields)}")

    with destination.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(fields.values())
        for row in rows:
            values = [row[i] if i < len(row) else None for i in indices]
            if any(value is not None for value in values):
                writer.writerow(values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xlsx", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    book = load_workbook(args.xlsx, read_only=True, data_only=True)
    try:
        export_sheet(book["Разметка"], {
            "ID строки": "row_id", "ID сценария": "scenario_id", "Срез": "slice",
            "Площадка": "platform", "Позиция": "planned_position",
        }, args.output_dir / "markup.csv")
        export_sheet(book["Сценарии"], {
            "ID": "scenario_id", "Текст запроса": "planned_query",
            "Тип запроса": "query_type", "Что ищем": "target", "Условие": "condition",
        }, args.output_dir / "scenarios.csv")
    finally:
        book.close()


if __name__ == "__main__":
    main()
