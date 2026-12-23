"""Сверка оценок в CSV до обсуждения и отдельный расчёт по согласованному файлу."""

import argparse
from statistics import mean
from pathlib import Path
from december import (
    DATA,
    Report,
    SITES,
    DAYS,
    TYPES,
    by_id,
    compare,
    csv_rows,
    jaccard,
    metrics,
    pair,
    require,
    score,
)
from part4_report import table


def read_labels(path, template):
    rows = by_id(csv_rows(path))
    expected = by_id(csv_rows(DATA / "blind" / template))
    require(rows.keys() == expected.keys(), f"{path}: набор ID отличается от бланка")
    for key, row in rows.items():
        ref = expected[key]
        require(
            all(row[k] == ref[k] for k in ("scenario_id", "platform", "constraint", "query")),
            f"{key}: изменён контекст",
        )
        for k in ("service", "condition", "evidence"):
            row[k] = row[k].strip().lower() if k != "evidence" else row[k].strip()
        require(
            row["service"] in ("2", "1", "0", "unknown") and row["evidence"],
            f"{key}: нужны оценка и основание",
        )
        choices = ("",) if ref["constraint"] == "Без условия" else ("да", "нет", "unknown")
        require(row["condition"] in choices, f"{key}: проверьте условие")
        row["context"] = (ref["platform"], ref["query"], ref["constraint"].lower())
    return rows


def agreement(a, b):
    service, condition, both = compare(b, a, b)
    count = sum(bool(x["condition"]) for x in b.values())
    diff = [[i, *pair(a[i]), *pair(b[i])] for i in b if pair(a[i]) != pair(b[i])]
    return [
        "# Согласие по контрольной выборке до обсуждения",
        f"В двух файлах сопоставлено {len(b)} из {len(a)} карточек. По услуге совпало {service}/{len(b)}, по условию {condition}/{count}, по всем полям {both}/{len(b)}.",
        "## Расхождения",
        (
            table(["ID", "Услуга A", "Условие A", "Услуга B", "Условие B"], diff)
            if diff
            else "Все оценки совпали."
        ),
    ]


def panel_cohort(report, final):
    # Derive membership exclusively from the validated IDs, independently of model grades.
    selected = {}
    for (period, p, s), run in report.chosen.items():
        slots = run["organic_top5"]
        if all(i in final for i in slots):
            selected[period, p, s] = score(slots, final)
    require(len(selected) == 64, "Нужны 64 полные пятёрки")
    repeated = {s for d, p, s in selected if d == DAYS[-1]}
    require(
        len(repeated) == 8
        and all(
            (d, p, s) in selected for d in (DAYS[0], DAYS[-1]) for p in SITES[:2] for s in repeated
        ),
        "Нарушена парность",
    )
    return selected, sorted(repeated)


def paired_jaccard(report, final):
    _, repeated = panel_cohort(report, final)
    pairs = {}
    for sid in repeated:
        for site in SITES[:2]:
            keys = [(d, site, sid) for d in (DAYS[0], DAYS[-1])]
            first, last = (report.chosen[k] for k in keys)
            require(
                all(first[f] == last[f] for f in ("entered_query", "city", "filters")),
                f"{sid} {site}: изменились условия поиска",
            )
            left, right = (set(report.people[k]) for k in keys)
            require(left and right and all(left | right), f"{sid} {site}: нет ID исполнителей")
            pairs[sid, site] = len(left & right), len(left | right), jaccard(left, right)
    return pairs


def overlap_table(report, final):
    pairs = paired_jaccard(report, final)
    sites = SITES[:2]
    averages = [mean(v[2] for (_, p), v in pairs.items() if p == site) for site in sites]
    counts = [sum(v[0] > 0 for (_, p), v in pairs.items() if p == site) for site in sites]
    rows = []
    for sid in sorted({s for s, _ in pairs}):
        row = [sid, report.plan[sid]["Текст запроса"]]
        for site in sites:
            common, total, value = pairs[sid, site]
            row.extend([f"{common}/{total}", f"{value:.4f}".replace(".", ",")])
        rows.append(row)
    return rows, [f"{v:.4f}".replace(".", ",") for v in averages], counts


def overlap_summary(report, final):
    rows, averages, counts = overlap_table(report, final)
    return [
        "### Жаккар для восьми повторных сценариев",
        "Сравнение 11–12 и 20 декабря внутри каждой площадки. Дробь показывает число общих ID "
        "исполнителей и число уникальных ID за две даты. Позиции внутри пятёрки не влияют на результат. "
        "Среднее рассчитано по восьми неокруглённым коэффициентам с одинаковым весом сценариев.",
        table(["ID", "Запрос", "Яндекс, ID", "Жаккар", "Профи.ру, ID", "Жаккар"], rows),
        f"Яндекс — среднее {averages[0]}, хотя бы один общий исполнитель в {counts[0]} из 8 пар. "
        f"Профи.ру — среднее {averages[1]}, совпадения в {counts[1]} из 8 пар. "
        "Это показатель состава выдачи. Качество ответов измеряется отдельно.",
    ]


def metric_rows(report, final):
    selected, repeated = panel_cohort(report, final)
    rows = []
    for d, subset in [(DAYS[0], None), (DAYS[0], repeated), (DAYS[-1], repeated)]:
        for p in SITES[:2]:
            for typ in ["Все", *TYPES]:
                vals = [
                    v
                    for (day, site, s), v in selected.items()
                    if (d, p) == (day, site)
                    and (subset is None or s in subset)
                    and (typ == "Все" or report.plan[s]["Тип запроса"] == typ)
                ]
                rows.append(
                    [d, "Повторяемые" if subset else "Полная", p, typ, len(vals), *metrics(vals)]
                )
    return rows


def results(report, final):
    rows = metric_rows(report, final)
    return [
        "## Итоговая разметка контрольной выборки",
        *overlap_summary(report, final),
        "Берутся только оценки из переданного итогового CSV. Повторяемые сценарии — одинаковые восемь в обе даты.",
        table(
            ["Декабрь", "Выборка", "Площадка", "Тип", "N", "Точность@5", "Есть ответ", "unknown"],
            rows,
        ),
    ]


def combine(base, a, b, decisions):
    require(a.keys() == b.keys() and a.keys() <= base.keys(), "Проверьте состав выборок")
    disputed = {k for k in a if pair(a[k]) != pair(b[k])}
    require(disputed == decisions.keys(), "Для каждого расхождения нужно ровно одно решение")
    final = dict(base)
    final.update(a)
    for k, item in decisions.items():
        choice = item["choice"]
        require(choice in ("A", "B") and item["reason"].strip(), f"{k}: проверьте решение")
        final[k] = (a if choice == "A" else b)[k]
    return final


def resolved():
    folder = DATA / "panel"
    base = read_labels(folder / "panel-A-320-draft.csv", "panel-A-320.csv")
    a = read_labels(folder / "panel-A-80.csv", "panel-B-80.csv")
    b = read_labels(folder / "panel-B-80.csv", "panel-B-80.csv")
    decisions = by_id(csv_rows(folder / "decisions.csv"))
    final = combine(base, a, b, decisions)
    saved = read_labels(folder / "resolved-320.csv", "panel-A-320.csv")
    require(final == saved, "Итоговый CSV расходится с исходными оценками и решениями")
    return a, b, final


def decision_rows(a, b, final):
    def grade(x):
        return " / ".join(filter(None, pair(x)))

    decisions = by_id(csv_rows(DATA / "panel" / "decisions.csv"))
    return [
        [n, a[k]["scenario_id"], a[k]["platform"], grade(a[k]), grade(b[k]),
         grade(final[k]), decisions[k]["reason"]]
        for n, k in enumerate(a, 1) if k in decisions
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["a", "b", "output"]:
        parser.add_argument(name, type=Path)
    parser.add_argument("--final", type=Path)
    args = parser.parse_args()
    require(args.output.suffix == ".md", "Нужен отдельный выходной файл .md")
    report = Report()
    report.validate_snapshot()
    template = "panel-B-80.csv" if len(csv_rows(args.a)) == 80 else "panel-A-320.csv"
    text = agreement(read_labels(args.a, template), read_labels(args.b, "panel-B-80.csv"))
    if args.final:
        text += results(report, read_labels(args.final, "panel-A-320.csv"))
    args.output.write_text("\n\n".join(text) + "\n", encoding="utf-8")
