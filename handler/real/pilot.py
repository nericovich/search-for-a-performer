"""Reproduce the two S025 captures with the project's adapter and SQLite handler."""
import argparse
import getpass
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
RUNS = (
    ("2026-12-11", "parser:7385caa1-c3c8-42ee-8bb5-0de040e1220b"),
    ("2026-12-12", "parser:1cc98685-cc3c-4844-af16-d8a4de059b85"),
)


def fetch(run_id, token):
    url = "https://kazeev.ru/search-api/v1/captures/" + quote(run_id, safe="")
    response = subprocess.run(
        ["curl", "-q", "--fail", "--silent", "--show-error", "--max-time", "45",
         "--header", "@-", url],
        input=f"Authorization: Bearer {token}\n".encode(),
        stdout=subprocess.PIPE, check=True,
    )
    return json.loads(response.stdout)


def prepare(capture, day, run_id, directory):
    local = datetime.fromisoformat(capture["collected_at"].replace("Z", "+00:00"))
    if local.tzinfo is None:
        raise ValueError(f"{run_id}: отсутствует часовой пояс")
    local = local.astimezone(ZoneInfo("Europe/Moscow"))
    expected = dict(run_id=run_id, scenario="S025", platform="Яндекс Исполнители",
                    status="ok", collection_date=day)
    if local.date().isoformat() != day or any(capture[k] != v for k, v in expected.items()):
        raise ValueError(f"{run_id}: изменились данные прогона")

    slots = sorted(capture["organic_top5"], key=lambda slot: slot["position"])
    if [slot["position"] for slot in slots] != [1, 2, 3, 4, 5]:
        raise ValueError(f"{run_id}: неверная нумерация топ-5")
    cards = directory / "cards.jsonl"
    with cards.open("w", encoding="utf-8") as stream:
        for slot in slots:
            if slot["state"] != "filled" or not slot.get("row_id"):
                raise ValueError(f"{run_id}: нужна подтверждённая пятёрка")
            matches = [r for r in capture["results"] if r["row_id"] == slot["row_id"]
                       and r["position"] == slot["result_position"] and r["is_ad"] is False]
            if len(matches) != 1:
                raise ValueError(f"{run_id}: не удалось сопоставить показ {slot['position']}")
            card = dict(matches[0], platform=capture["platform"])
            print(json.dumps(card), file=stream)

    observation = dict(capture, scenario_id=capture["scenario"], collection_id=run_id,
                       collected_at=local.isoformat(), organic_top5=slots)
    journal = directory / "search_results.jsonl"
    journal.write_text(json.dumps(observation) + "\n", encoding="utf-8")
    result = directory / (day + ".jsonl")
    subprocess.run(["node", HERE.parent / "from_normalized.ts", cards, journal, result], check=True)
    return result


def verify(binary, directory, rounds):
    def run(name, *files):
        output = directory / name
        subprocess.run([binary, directory / (name + ".sqlite"), output, *files], check=True)
        return [(output / filename).read_bytes() for filename in ("daily.csv", "changes.csv")]

    batch = run("batch", *rounds)
    run("incremental", rounds[0])
    if run("incremental", rounds[1]) != batch:
        raise RuntimeError("Результат добавления даты отличается от пакетной загрузки")
    if run("incremental", rounds[1]) != batch:
        raise RuntimeError("Повторная загрузка изменила результат")
    for filename, data in zip(("daily.csv", "changes.csv"), batch):
        if (HERE / filename).read_bytes() != data:
            raise RuntimeError(f"{filename} отличается от опубликованного результата")
    print("Оба CSV совпали при пакетной загрузке, добавлении даты и повторном импорте.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handler", type=Path)
    args = parser.parse_args()
    token = os.environ.pop("API_TOKEN", None) or getpass.getpass("Токен чтения API: ")
    with TemporaryDirectory() as work:
        directory = Path(work)
        rounds = [prepare(fetch(run, token), day, run, directory) for day, run in RUNS]
        verify(args.handler.resolve(), directory, rounds)


if __name__ == "__main__":
    main()
