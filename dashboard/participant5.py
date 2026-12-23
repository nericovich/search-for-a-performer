"""Сверка отчёта №5 с историей первых попыток по московским датам."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from math import isclose
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from december import DATA, SITES, Report, csv_rows, require
from part4_report import table

FOLDER = DATA / "participant5"
ARCHIVE_SHA256 = "6d98fbd85bc489d68cb233f4966f5b849f3865118b92335d66640ec67e289030"
FILES = (
    "benchmark.csv",
    "coverage.csv",
    "daily.csv",
    "changes.csv",
    "excluded.csv",
    "duplicates.csv",
    "duplicates_daily.csv",
    "repeats_between_dates.csv",
    "jaccard_daily.csv",
    "summary.json",
)


def first_attempts(report):
    result = {}
    for run in sorted(report.runs, key=lambda v: v["order"]):
        result.setdefault((run["date"], run["platform"], run["scenario"]), run)
    return result


def population(report):
    for (date, site, sid), run in first_attempts(report).items():
        if site == SITES[2] and run["status"] == "ok":
            continue
        slots = run["organic_top5"]
        require("unknown" not in slots, run["run_id"])
        ids = [report.cards[key]["performer"] for key in slots if key != "empty"]
        require(all(ids) and (len(ids) == 5 if run["status"] == "ok" else not ids), run["run_id"])
        yield dict(date=date, platform=site, scenario_id=sid, status=run["status"], performers=ids)


def import_archive(report, archive):
    """Сверить последовательность ID до копирования только обезличенных таблиц."""
    require(
        hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA256, "Другая версия архива"
    )
    expected = {(v["date"], v["platform"], v["scenario_id"]): v for v in population(report)}
    direct, reverse = {}, {}
    with ZipFile(archive) as source:
        for date in sorted({k[0] for k in expected}):
            for line in source.read(f"final/{date}.jsonl").splitlines():
                row = json.loads(line)
                p = row["platform"]
                ref = expected.pop((date, p, row["scenario_id"]))
                require(row["date"] == date and row["status"] == ref["status"], "Дата или статус")
                for raw, token in zip(row["performers"], ref["performers"], strict=True):
                    require(
                        direct.setdefault((p, raw), token) == token
                        and reverse.setdefault((p, token), raw) == raw,
                        "ID исполнителя изменился",
                    )
        require(not expected and len(direct) == 145, "Неполный набор выдач")
        FOLDER.mkdir(exist_ok=True)
        for name in FILES:
            (FOLDER / name).write_bytes(source.read("final/" + name).replace(b"\r\n", b"\n"))


def number(v, digits=4):
    return f"{v:.{digits}f}".replace(".", ",")


def check(report, folder=FOLDER):
    def rows(name):
        return csv_rows(folder / (name + ".csv"))

    meta = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    attempts = first_attempts(report)
    coverage = Counter((r["date"], r["platform"], r["status"]) for r in report.runs)
    require(
        coverage
        == {(r["day"], r["platform"], r["status"]): int(r["attempts"]) for r in rows("coverage")},
        "Покрытие №5",
    )
    excluded = Counter(
        (day, p, "missing_provider_id")
        for (day, p, s), v in attempts.items()
        if p == SITES[2] and v["status"] == "ok"
    )
    require(
        excluded
        == {
            (r["day"], r["platform"], r["reason"]): int(r["observations"]) for r in rows("excluded")
        },
        "Исключения №5",
    )
    source = list(population(report))
    require(
        (len(report.runs), len(attempts), len(source))
        == (meta["api_attempts"], meta["first_attempts"], meta["included_observations"])
        == (1022, 1009, 674),
        "Выборка №5",
    )
    groups = defaultdict(list)
    last = {}
    pairs = {}
    by_date = defaultdict(list)
    by_site = defaultdict(list)
    for r in sorted(source, key=lambda x: x["date"]):
        d, p, s = r["date"], r["platform"], r["scenario_id"]
        ids = set(r["performers"])
        groups[d, p].append(r)
        if (p, s) in last:
            old_day, old = last[p, s]
            common, total = len(old & ids), len(old | ids)
            pairs[old_day, d, p, s] = (common, total, len(old), len(ids))
            by_date[old_day, d, p].append(common / total)
            by_site[p].append(common / total)
        last[p, s] = (d, ids)
    for name in ("changes", "repeats_between_dates"):
        seen = set()
        for row in rows(name):
            key = tuple(row[k] for k in ("previous_day", "day", "platform", "scenario"))
            require(key not in seen, "Повтор пары")
            seen.add(key)
            c, n, prev, cur = pairs[key]
            if name == "changes":
                require(
                    (int(row["common"]), int(row["total"])) == (c, n)
                    and isclose(float(row["jaccard"]), c / n),
                    "Жаккар №5",
                )
            else:
                require(
                    (
                        int(row["previous_unique"]),
                        int(row["current_unique"]),
                        int(row["repeated_performers"]),
                    )
                    == (prev, cur, c),
                    "Повторы №5",
                )
                require(
                    (
                        isclose(float(row["repeat_share"]), c / cur)
                        if cur
                        else not row["repeat_share"]
                    ),
                    "Доля повторов №5",
                )
        require(seen == pairs.keys(), "Пропущены сравнения")
    require(
        len(pairs) == meta["comparable_changes"] == 433
        and sum(x[0] for x in pairs.values()) == meta["between_date_repeated_appearances"] == 381
        and sum(x[3] for x in pairs.values()) == meta["between_date_current_unique_sum"] == 2145,
        "Итоги сравнений №5",
    )
    require(
        isclose(mean(x[0] / x[1] for x in pairs.values()), meta["mean_jaccard"]), "Общее среднее №5"
    )
    for p, values in by_site.items():
        stats = meta["platform_jaccard"][p]
        require(
            stats["comparisons"] == len(values) and isclose(stats["mean_jaccard"], mean(values)), p
        )
    intervals = []
    for row in rows("jaccard_daily"):
        a, b, p = row["previous_day"], row["day"], row["platform"]
        vals = by_date.pop((a, b, p))
        require(
            len(vals) == int(row["comparisons"])
            and isclose(mean(vals), float(row["mean_jaccard"])),
            "Интервал №5",
        )
        intervals.append([a[-2:] + "–" + b[-2:], p, len(vals), number(mean(vals))])
    require(not by_date, "Пропущен интервал")
    for name in ("duplicates", "duplicates_daily"):
        counts = {}
        for row in rows(name):
            key = row["day"], row["platform"]
            if name == "duplicates":
                key += row["scenario"], row["status"]
                n = 1
            else:
                n = int(row["observations"])
            positions = int(row["positions"])
            require(
                key not in counts
                and int(row["duplicate_positions"]) == 0
                and (
                    float(row["duplicate_share"]) == 0 if positions else not row["duplicate_share"]
                ),
                name,
            )
            counts[key] = (n, positions)
        if name == "duplicates":
            expected_counts = {
                (v["date"], v["platform"], v["scenario_id"], v["status"]): (1, len(v["performers"]))
                for v in source
            }
        else:
            expected_counts = {
                key: (len(values), sum(len(v["performers"]) for v in values))
                for key, values in groups.items()
            }
        require(counts == expected_counts, name)
    daily = []
    for row in rows("daily"):
        d, p = row["day"], row["platform"]
        block = groups.pop((d, p))
        n = len(block)
        empty = sum(v["status"] == "empty" for v in block)
        positions = sum(len(v["performers"]) for v in block)
        require(
            n == int(row["attempts"])
            and empty == int(row["empty"])
            and float(row["availability"]) == 1
            and isclose(float(row["mean_length"]), positions / n)
            and int(row["duplicate_positions"]) == 0,
            "Итоги дня №5",
        )
        daily.append([d[-2:], p, n, empty, positions, "100%", number(positions / n, 2)])
    require(
        not groups
        and sum(len(r["performers"]) for r in source) == meta["positions"] == 3320
        and sum(len(r["performers"]) - len(set(r["performers"])) for r in source)
        == meta["duplicate_positions"]
        == 0,
        "Позиции №5",
    )
    benchmarks = rows("benchmark")
    require(
        benchmarks == meta["benchmark"] and meta["benchmark_environment"]["trials"] == 5,
        "Замеры №5",
    )
    names = {
        "one_date": "11 декабря",
        "append_last": "Добавление 20 декабря",
        "full_archive": "Все четыре даты",
    }
    times = []
    for item in benchmarks:
        mode = item["mode"]
        expected = (
            sum(v["date"].endswith("11" if mode == "one_date" else "20") for v in source)
            if mode != "full_archive"
            else len(source)
        )
        require(int(item["input_snapshots"]) == expected, mode)
        times.append(
            [
                names.pop(mode),
                expected,
                number(float(item["elapsed_ms"]), 3),
                number(int(item["peak_rss_bytes"]) / 1048576, 2),
            ]
        )
    require(not names, "Пропущен режим замера")
    return daily, intervals, times


def section(report):
    daily, intervals, times = check(report)
    return [
        "## Массовая обработка по данным участника №5",
        "Выгрузка от 22 декабря 2026 года. Из 1 128 запусков участник №5 исключил 106 архивных с неизвестным статусом. Для 1 022 декабрьских попыток выбрана первая на каждую московскую дату, площадку и сценарий. Из 1 009 таких наблюдений исключены 335 непустых выдач Авито без стабильного ID продавца в этой выгрузке. Остались 674 наблюдения, в том числе 10 пустых. Средняя длина с учётом пустых — 4,93. [Покрытие](../outputs/part4/participant5/coverage.csv) · [Исключения](../outputs/part4/participant5/excluded.csv).",
        table(
            ["Декабрь", "Площадка", "Выдач", "Пустых", "Позиций", "Доступность", "Средняя длина"],
            daily,
        ),
        "Единственное наблюдение Авито — пустая выдача S038. По нему нельзя судить о типичной длине. Доступность означает успешную загрузку и разбор, включая пустой ответ. [Данные по дням](../outputs/part4/participant5/daily.csv).",
        "### Состав выдачи и повторы",
        "На 3 320 позициях повторов одного исполнителя внутри выдачи нет. Между соседними доступными датами совпало 381 из 2 145 появлений исполнителей в более поздних выдачах (17,76%). Один человек может встречаться в нескольких парах. В четырёх парах поздняя выдача пустая, доля повторов для такой пары не определена.",
        "Жаккар равен размеру пересечения, делённому на размер объединения ID. Среднее по 433 парам — 0,1190. Для Профи.ру — 0,1624 (216 пар), для Яндекса — 0,0758 (217 пар). Интервалы от одного до пяти дней не описывают изменение за неделю.",
        table(["Декабрь", "Площадка", "Пар", "Средний Жаккар"], intervals),
        "[Все пары](../outputs/part4/participant5/changes.csv) · [Интервалы](../outputs/part4/participant5/jaccard_daily.csv) · [Повторы в выдачах](../outputs/part4/participant5/duplicates.csv) · [По дням](../outputs/part4/participant5/duplicates_daily.csv) · [Между датами](../outputs/part4/participant5/repeats_between_dates.csv).",
        "### Замеры участника №5",
        table(["Режим", "Снимков на входе", "Время, мс", "Пиковый RSS, МиБ"], times),
        "Медианы времени и пикового RSS пяти запусков после прогрева. macOS arm64, C++17 с -O2. Замеры включают запуск процесса, импорт в SQLite и полный экспорт CSV. Загрузка API и нормализация исключены. Обновление читает 240 новых снимков и экспортирует итог по 674. По отчёту участника №5 результаты совпали при полной, поэтапной и обратной загрузке, а также после повторного импорта последней даты. [Замеры](../outputs/part4/participant5/benchmark.csv) · [Сводка и окружение](../outputs/part4/participant5/summary.json).",
        "## Контрольный расчёт на выборке части 4",
        "Здесь последняя выбранная попытка за раунд. Даты 11 и 12 декабря объединены, поэтому S025 Яндекса учтён один раз. После повторов все 1 008 выдач непустые. Из них 330 с неподтверждённым порядком исключены. Среди оставшихся 678 есть шесть пятёрок Авито с ID продавцов из отдельной проверки. Сравнение первых и последних дат использует только общие сценарии. Из-за разного отбора выдач и интервалов показатели и время двух расчётов нельзя сравнивать напрямую.",
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    report = Report()
    import_archive(report, args.archive)
    print(check(report))
