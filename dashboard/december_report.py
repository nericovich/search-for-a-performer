"""Воспроизводимый Markdown и выборки для проверки без доступа к API."""

import argparse
import csv
import hashlib
import json
from statistics import median
from pathlib import Path

from december import DATA, DAYS, ROOT, SITES, TYPES, Report, pair, require, csv_rows
from part4_report import table
from review_audit import read
import participant5


def timing(report):
    meta = json.loads((DATA / "timing.json").read_text(encoding="utf-8"))
    raw = "".join(
        json.dumps(r, ensure_ascii=False) + "\n"
        for r in sorted(report.history(), key=lambda x: x["date"])
    )
    require(
        hashlib.sha256(raw.encode()).hexdigest() == meta["input_sha256"],
        "Вход для замеров изменился",
    )
    require(
        hashlib.sha256((ROOT / "handler/main.cpp").read_bytes()).hexdigest()
        == meta["source_sha256"],
        "Обработчик изменился",
    )
    require(len(csv_rows(DATA / "changes.csv")) == meta["pairs"] == 436, "Неполная история")
    rows = []
    for mode, name in [
        ("day", "20 декабря"),
        ("all", "Вся история"),
        ("append", "Добавление 20 декабря"),
    ]:
        samples = meta["samples"][mode]
        rows.append(
            [
                name,
                meta["rows" if mode == "all" else "last"],
                f"{median(t for t,m in samples):.2f}".replace(".", ","),
                f"{max(m for t,m in samples)/1048576:.2f}".replace(".", ","),
            ]
        )
    return rows


def review_templates(report, folder):
    folder.mkdir(exist_ok=True, parents=True)
    ids = sorted(read(next((ROOT / "outputs").glob("*/Разметка A*119*.xlsx")), "A"))
    common = report.common[SITES[0]] & report.common[SITES[1]]
    groups = [
        sorted(i for i in common if report.plan[i]["Тип запроса"] == typ)[:6] for typ in TYPES
    ]
    initial = [s for group in groups for s in group]
    repeat = [s for group in groups for s in group[:2]]

    def cards(scenarios, period):
        return [
            key
            for s in scenarios
            for p in SITES[:2]
            for key in report.chosen[period, p, s]["organic_top5"]
        ]

    current = cards(repeat, DAYS[0]) + cards(repeat, DAYS[-1])
    first = cards(initial, DAYS[0]) + cards(repeat, DAYS[-1])
    # Each type and period contributes exactly a quarter, independent of ratings.
    second = []
    for group in groups:
        for period, selected in [(DAYS[0], group), (DAYS[-1], group[:2])]:
            pool = cards(selected, period)
            second.extend(
                sorted(pool, key=lambda key: hashlib.sha256(key.encode()).digest())[
                    : len(pool) // 4
                ]
            )
    require(
        len(set(current)) == 160 and len(ids) == 119 and set(ids) <= set(report.cards),
        "Выборка неполна",
    )
    require(
        len(set(first)) == 320 and len(set(second)) == 80 and set(second) <= set(first),
        "Нарушена доля двойной разметки",
    )
    for label, keys in [
        ("archive-119", ids),
        ("paired-160", current),
        ("panel-A-320", first),
        ("panel-B-80", second),
    ]:
        with (folder / (label + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(
                [
                    "row_id",
                    "scenario_id",
                    "platform",
                    "query",
                    "constraint",
                    "service",
                    "condition",
                    "evidence",
                ]
            )
            for rid in keys:
                r = report.cards[rid]
                plan = report.plan[r["scenario"]]
                writer.writerow(
                    [
                        rid,
                        r["scenario"],
                        r["platform"],
                        plan["Текст запроса"],
                        plan["Условие"],
                        "",
                        "",
                        "",
                    ]
                )


def render(r):
    r.validate_snapshot()
    text = [
        "# Качество поиска исполнителей в Санкт-Петербурге",
        "[Дашборд на Диске](https://disk.yandex.ru/i/5EjXSoj2mwCJ2w) • [PDF](../outputs/search-quality-demo-2026-12-13.pdf) • [Методика и команды](README.md)",
        "Ремонт стиральных машин, данные по 20 декабря 2026 года. Метрики релевантности декабря — предварительная оценка Qwen 3.5 9B. В согласованной книге нет декабрьских карточек. Проверку 53 HTML выполнял ИИ. Согласие двух участников на декабрьской выборке пока не измерено.",
        "## Какие запросы сложнее",
        "На Яндексе 20 декабря для 24 запросов с ограничением точный ответ подтверждён моделью только в 11 случаях. Верхняя граница достигает 24 из 24. У 76 из 120 карточек этой группы есть unknown. Уточнение условий прямо в карточке поможет отличить отсутствие предложения от недостатка сведений.",
        "На Профи.ру по 30 конкретным операциям модель подтвердила точный ответ в одном сценарии. В первом сборе searchTerm в ссылках отличается от введённого запроса у 280 из 480 карточек. Во втором это поле отсутствует у 595 из 600, в третьем у 600 из 600. Отличие может отражать рубрику. Нужна проверка соответствия рубрик запросам и независимая оценка выборки. Эти выводы относятся только к собранным сценариям.",
        "## Покрытие",
        "Из 5 540 строк API у 5 535 есть карточка, включая 475 архивных. Пять пробелов S004 при повторе на Яндексе не являются нулевыми оценками. Архив исключён из органического топ-5 из-за неизвестного ранга. В декабре отобран последний запуск с selected=true на сценарий, площадку и раунд. Время определяется по Москве. Из 1 022 попыток 10 пустых. После повторов все 1 008 выдач доступны, 678 имеют полную подтверждённую пятёрку, 330 на Авито имеют неопределённый порядок.",
        table(
            [
                "Декабрь",
                "Запуски",
                "Пустые попытки",
                "Ошибки загрузки / разбора",
                "Выбрано",
                "Полных пятёрок",
            ],
            [
                [
                    d,
                    len(runs),
                    sum(v["status"] == "empty" for v in runs),
                    sum(v["status"] in ("load_error", "parse_error") for v in runs),
                    sum(k[0] == d for k in r.chosen),
                    sum(k[0] == d for k in r.scores),
                ]
                for d in DAYS
                for runs in [[v for v in r.runs if v["period"] == d]]
            ],
        ),
        "Доступность по журналу — 100% с учётом корректно загруженных пустых ответов. После повторных попыток средняя видимая длина — 5. Органическая длина известна полностью только у 678 выдач. В истории исполнителей учитывается именно эта подвыборка.",
        "Каждый запрос имеет одинаковый вес. Для точного ответа нужны услуга 2 и выполнение заданного условия. Точность — доля совпадений из пяти мест, включая пустые. «Есть ответ» — доля запросов хотя бы с одним совпадением. Верхняя граница допускает unknown только при отсутствии опровергающего поля. В unknown считаются карточки с хотя бы одним неопределённым полем. Неизвестный ранг исключает выдачу целиком. Прочерк означает отсутствие данных для расчёта.",
        "## Площадки и типы запросов",
        "Яндекс и Профи.ру сравниваются на одних и тех же сценариях внутри даты. Авито — пилот. В столбце N все выбранные выдачи, в «Учтено» только пригодные для оценки. Короткая выдача содержит от одного до четырёх подтверждённых мест при известном состоянии остальных.",
    ]
    for d in DAYS:
        text.extend(
            [
                "### " + d + " декабря",
                table(
                    [
                        "Площадка",
                        "Тип",
                        "N",
                        "Учтено",
                        "Короткие",
                        "Пустые",
                        "Недоступны",
                        "Ранг неясен",
                        "Точность",
                        "Есть ответ",
                        "unknown",
                    ],
                    [r.by_type(d, p, t) for p in SITES for t in TYPES],
                ),
            ]
        )
    h = ["Площадка", "Декабрь", "Сценариев", "Точность", "Есть ответ", "unknown"]
    text += [
        "## Все доступные для оценки сценарии",
        table(h, [r.summary(d, p) for d in DAYS for p in SITES]),
        "## Одинаковые сценарии во всех трёх сборах",
        "Первый и последний сборы разделены 8–9 календарными днями. 16 декабря — промежуточный сбор. На Яндексе и Профи.ру общие S025–S120. Основные S001–S024 в первом декабрьском сборе отсутствуют.",
        table(h, [r.summary(d, p, r.common[p]) for p in SITES for d in DAYS]),
        "### Только общие для трёх площадок",
        "S054 и S060 относятся к общим услугам. Два сценария не позволяют построить общий рейтинг.",
        table(h, [r.summary(d, p, r.common[SITES[2]]) for d in DAYS for p in SITES]),
        *participant5.section(r),
        "Жаккар рассчитан отдельно в каждой паре между 11–12 и 20 декабря. Среднее по сценариям, без весов. Для Авито использован ID продавца. Во всех 678 полных выдачах по пять позиций. Две повторные позиции на Авито, по одной в S060 первого сбора и S054 16 декабря. В остальных полных пятёрках исполнители различны.",
        table(
            ["Площадка", "Пар", "Без общих ID", "Одинаковый состав", "Средний Жаккар"],
            [r.changes(p) for p in SITES],
        ),
        "Обработчик C++ участника 5 запущен локально на подтверждённой части реальных данных. [Ежедневные итоги](../outputs/part4/daily.csv) и [436 сравнений соседних дат](../outputs/part4/changes.csv) совпали при полной загрузке и добавлении последнего раунда. Повторный импорт новых строк не меняет CSV.",
        table(["Режим", "Прочитано выдач", "Медиана, мс", "Макс. RSS, МиБ"], timing(r)),
        "Семь запусков после прогрева, macOS arm64, Apple clang 21, SQLite. Измеряется запуск процесса, импорт подготовленных строк, обновление истории и экспорт. Загрузка API, нормализация и оценка Qwen исключены. При добавлении читаются только новые строки, пересчитываются затронутые пары. Экспорт охватывает всю историю. [Исходные замеры](../outputs/part4/timing.json).",
        "## Проверка оценок",
        table(
            ["Сверка", "Услуга", "Условие", "Полное совпадение"],
            [
                [name, f"{v[0]} / {n}", f"{v[1]} / {m}", f"{v[2]} / {n}"]
                for name, v, n, m in [
                    ("Архив A/B до обсуждения", r.agreement, 45, 15),
                    ("Архив Qwen и команда", r.matches, 45, 15),
                    ("Декабрь Qwen и проверка ИИ", r.cross, 36, 18),
                ]
            ],
        ),
        "В книгах A и B по 119 ID, но заполнены обе оценки услуги только для 45 карточек. В листе «Разбор ошибок» A обозначена как разметка ассистента, B восстановлена из отчёта. Для 25% из 475 нужны 119 независимых пар. Два участника должны оценить карточки независимо. [Решения по 15 спорным карточкам A/B](результаты.md) относятся к исходному архиву.",
        "Из 17 расхождений Qwen с согласованной книгой проверка ИИ поддержала 9 оценок команды и 7 оценок модели. В S004-1-2-4 предложена третья оценка. В декабре проверены 36 карточек с разными сценариями, по четыре на площадку и раунд, две с условием и две без. Статус рекламы не влиял на этот отбор. Это диагностическая выборка.",
        "### Что ещё нужно для независимой проверки",
        "Подготовлена отдельная контрольная выборка из расширенного набора. В первом сборе за 16 ч 12 мин доступны 24 выбранных сценария на двух площадках, через 8–9 дней повторены восемь. Взяты первые шесть ID каждого типа среди общих сценариев, для повтора первые два из шести. Это дополнительная выборка, исходные S001–S024 в ней не подменены. Оценки Qwen при отборе не использовались.",
        "[Бланк A на 320 карточек](../outputs/part4/blind/panel-A-320.csv) и [бланк B на 80](../outputs/part4/blind/panel-B-80.csv) дают 25% двойной оценки только в этой выборке после независимого заполнения. Сейчас бланки пусты. На всю декабрьскую историю эту долю переносить нельзя.",
        "## S019. Как улучшить поиск",
        "По согласованным оценкам 9 из 15 сохранённых карточек подтверждают замену сливного насоса с выездом, для двух данных недостаточно. Порядок после исключения рекламы не установлен. [Свидетельства и вывод парсера](демо-S019.md).",
        "Предложение — отдельно хранить подтверждение выезда для каждой операции и поднимать такие ответы по запросам «на дому». На одинаковых запросах сравнить обе версии ранжирования по проверенной точности топ-5 и доле сценариев с ответом. Следить, чтобы доля пустых выдач не выросла.",
        "## Сверка по сохранённым HTML",
        "Оценки приведены в порядке «услуга / условие». Для запроса без ограничения показана только услуга. В колонке команды прочерк означает отсутствие согласованной разметки.",
    ]

    def mark(x):
        return " / ".join(filter(None, pair(x))) if x else "—"

    for title, ids in [("17 расхождений в архиве", r.disputes), ("36 декабрьских карточек", r.new)]:
        text += [
            "### " + title,
            table(
                [
                    "ID",
                    "Запрос",
                    "Площадка",
                    "Команда",
                    "Qwen",
                    "Сверка ИИ",
                    "Фрагмент карточки",
                    "Обоснование",
                ],
                [
                    [
                        i,
                        r.plan[r.cards[i]["scenario"]]["Текст запроса"],
                        r.cards[i]["platform"],
                        mark(r.final.get(i)),
                        mark(r.labels[i]),
                        mark(v),
                        v["quote"],
                        v["reason"],
                    ]
                    for i, v in r.review.items()
                    if i in ids
                ],
            ),
        ]
    return "\n\n".join(text) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--templates", type=Path)
    args = parser.parse_args()
    report = Report()
    args.output.write_text(render(report), encoding="utf-8")
    if args.templates:
        review_templates(report, args.templates)
