"""Общий расчёт Markdown, PDF и входов обработчика для трёх сборов декабря."""

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import mean

from agreed_report import analyze
from api_report import BOOK, ROOT
from part4_report import bounds, interval
from review_audit import read, clean

DATA = ROOT / "outputs" / "part4"
DAYS = ["11–12", "16", "20"]
SITES = ["Яндекс Исполнители", "Профи.ру", "Авито Услуги"]
TYPES = ["Общая услуга", "Конкретная операция", "Объект / бренд", "С ограничением"]
PERIOD = {
    "2026-12-11": DAYS[0],
    "2026-12-12": DAYS[0],
    "2026-12-16": DAYS[1],
    "2026-12-20": DAYS[2],
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def csv_rows(file):
    with file.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def by_id(rows):
    indexed = {r["row_id"]: r for r in rows}
    require(len(indexed) == len(rows) and all(indexed), "Повтор или пустой row_id")
    return indexed


def score(slots, labels):
    require(len(slots) == 5, "Нужны пять позиций")
    if "unknown" in slots:
        return None
    ids = [i for i in slots if i != "empty"]
    require(len(set(ids)) == len(ids), "Повтор позиции")
    values = [bounds(labels[i]) for i in ids]
    require(None not in values, "Неполная оценка")
    uncertain = sum("unknown" in (labels[i]["service"], labels[i]["condition"]) for i in ids)
    return sum(a for a, b in values), sum(b for a, b in values), uncertain, len(ids)


def metrics(values):
    if not values:
        return ["—", "—", "—"]
    n = len(values)
    return [
        interval([sum(v[j] for v in values) / (5 * n) for j in (0, 1)]),
        interval([sum(v[j] > 0 for v in values) / n for j in (0, 1)]),
        f"{sum(v[2] for v in values)}/{sum(v[3] for v in values)}",
    ]


def pair(r):
    return r["service"], r["condition"]


def compare(ids, a, b):
    return (
        sum(a[i]["service"] == b[i]["service"] for i in ids),
        sum(bool(a[i]["condition"]) and a[i]["condition"] == b[i]["condition"] for i in ids),
        sum(pair(a[i]) == pair(b[i]) for i in ids),
    )


def jaccard(a, b):
    return len(a & b) / len(a | b) if a or b else None


class Report:
    def __init__(self):
        _, self.plan, _, self.final, _ = analyze(BOOK)
        self.cards = by_id(csv_rows(DATA / "cards.csv"))
        self.labels = {}
        for key, c in self.cards.items():
            s = self.plan[c["scenario"]]
            cond = {"yes": "да", "no": "нет", "unknown": "unknown", "": ""}[c["condition"]]
            require(
                (not cond) == (s["Условие"] == "Без условия")
                and c["service"] in ("0", "1", "2", "unknown"),
                key,
            )
            self.labels[key] = dict(
                service=c["service"],
                condition=cond,
                context=(c["platform"], s["Текст запроса"], clean(s["Условие"])),
            )
        self.runs = []
        self.chosen = {}
        seen = set()
        for line in (DATA / "runs.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            run = r["run_id"]
            require(run not in seen and len(r["normalization"]) == 64, run)
            seen.add(run)
            time = datetime.fromisoformat(r["collected_at"].replace("Z", "+00:00"))
            require(time.tzinfo is not None, run)
            r["date"] = time.astimezone(timezone(timedelta(hours=3))).date().isoformat()
            d = PERIOD[r["date"]]
            p, s = r["platform"], r["scenario"]
            require(p in SITES and r["city"] == "Санкт-Петербург" and r["filters"] == {}, run)
            require(clean(r["entered_query"]) == clean(self.plan[s]["Текст запроса"]), run)
            require(r["status"] in ("empty", "ok", "load_error", "parse_error"), run)
            require(r["status"] != "empty" or r["organic_top5"] == ["empty"] * 5, run)
            r["period"] = d
            r["order"] = (time, run)
            self.runs.append(r)
            key = d, p, s
            if r["selected"] and (key not in self.chosen or r["order"] > self.chosen[key]["order"]):
                self.chosen[key] = r
        self.scores = {}
        self.people = {}
        for key, r in self.chosen.items():
            if r["status"] not in ("ok", "empty"):
                continue
            slots = r["organic_top5"]
            result = score(slots, self.labels)
            if result is None:
                continue
            people = []
            for rid in slots:
                if rid == "empty":
                    continue
                card = self.cards[rid]
                require(
                    rid.rsplit(":", 1)[0] == r["run_id"]
                    and card["scenario"] == key[2]
                    and card["platform"] == key[1]
                    and card["performer"],
                    rid,
                )
                people.append(card["performer"])
            self.scores[key] = result
            self.people[key] = people
        self.common = {p: set.intersection(*(self.ids(d, p) for d in DAYS)) for p in SITES}
        for p, ids in self.common.items():
            for sid in ids:
                a, b = [self.chosen[d, p, sid]["order"][0] for d in (DAYS[0], DAYS[-1])]
                require(timedelta(days=7) <= b - a <= timedelta(days=10), sid)
        self.review = by_id(csv_rows(DATA / "review.csv"))
        self.disputes = {i for i in self.final if pair(self.final[i]) != pair(self.labels[i])}
        require(
            self.disputes == {i for i in self.review if i.startswith("S")},
            "Изменилась выборка расхождений",
        )
        self.new = set(self.review) - self.disputes
        self.matches = compare(self.final, self.final, self.labels)
        self.cross = compare(self.new, self.review, self.labels)
        self.decisions = Counter(
            (
                "команда"
                if pair(self.review[i]) == pair(self.final[i])
                else "Qwen" if pair(self.review[i]) == pair(self.labels[i]) else "иная"
            )
            for i in self.disputes
        )
        a, b = [
            read(next((ROOT / "outputs").glob("*/Разметка " + letter + "*119*.xlsx")), letter)
            for letter in "AB"
        ]
        require(
            set(a) == set(b) and all(a[i]["context"] == b[i]["context"] for i in a), "Контекст A/B"
        )
        self.dual = {i for i in a if a[i]["service"] and b[i]["service"]}
        require(self.dual == set(self.final), "Проверьте соответствие A/B и итоговых оценок")
        self.agreement = compare(self.dual, a, b)

    def ids(self, d, p):
        return {s for day, site, s in self.scores if (day, site) == (d, p)}

    def summary(self, d, p, ids=None):
        keys = self.ids(d, p) if ids is None else ids
        return [p, d, len(keys), *metrics([self.scores[d, p, s] for s in keys])]

    def by_type(self, d, p, typ):
        keys = [k for k in self.chosen if k[:2] == (d, p) and self.plan[k[2]]["Тип запроса"] == typ]
        values = [self.scores[k] for k in keys if k in self.scores]
        errors = sum(self.chosen[k]["status"] not in ("ok", "empty") for k in keys)
        return [
            p,
            typ,
            len(keys),
            len(values),
            sum(0 < v[3] < 5 for v in values),
            sum(v[3] == 0 for v in values),
            errors,
            len(keys) - errors - len(values),
            *metrics(values),
        ]

    def changes(self, p):
        cohorts = [
            (set(self.people[DAYS[0], p, s]), set(self.people[DAYS[-1], p, s]))
            for s in self.common[p]
        ]
        values = [jaccard(a, b) for a, b in cohorts if a or b]
        return [
            p,
            len(values),
            sum(not a & b for a, b in cohorts if a or b),
            sum(a == b for a, b in cohorts if a or b),
            f"{mean(values):.4f}".replace(".", ",") if values else "—",
        ]

    def history(self):
        for k, r in sorted(self.chosen.items()):
            if k in self.people:
                yield dict(
                    date=r["date"],
                    platform=k[1],
                    scenario_id=k[2],
                    status=r["status"],
                    performers=self.people[k],
                )

    def validate_snapshot(self):
        # The narrative and HTML evidence refer to this specific export.
        for line in (DATA / "snapshot.sha256").read_text(encoding="utf-8").splitlines():
            expected, path = line.split("  ", 1)
            require(
                hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == expected,
                f"Изменился {path}. Перед выпуском сверьте выводы и обновите контрольные суммы.",
            )
        require(
            sum(x["status"] == "empty" for x in self.runs) == 10
            and all(x["status"] in ("ok", "empty") for x in self.runs),
            "Статусы попыток",
        )
        require(
            all(self.ids(d, SITES[2]) == {"S054", "S060"} for d in DAYS), "Изменился состав Авито"
        )
        require(len(self.final) == 45 and len(self.disputes) == 17, "Размер согласованной выборки")

        require(
            (len(self.cards), len(self.runs), len(self.chosen), len(self.scores))
            == (5535, 1022, 1008, 678),
            "Покрытие не соответствует декабрьской выгрузке",
        )
        require(
            [len(self.common[p]) for p in SITES] == [96, 96, 2]
            and self.common[SITES[2]] == {"S054", "S060"},
            "Общие сценарии",
        )
        require(
            self.agreement == (31, 13, 30)
            and self.matches == (30, 12, 28)
            and self.cross == (29, 14, 26),
            "Сверка оценок",
        )
        require(
            self.decisions == {"команда": 9, "Qwen": 7, "иная": 1} and len(self.new) == 36,
            "Сверка HTML",
        )
        require(all(v[3] == 5 for v in self.scores.values()), "Неполная пятёрка")
        require(
            all(r["status"] == "ok" for r in self.chosen.values()),
            "Проверить статусы последних попыток",
        )
        require(
            all(self.ids(d, SITES[0]) == self.ids(d, SITES[1]) for d in DAYS),
            "Несопоставимые площадки",
        )
