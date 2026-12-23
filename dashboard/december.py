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
from review_audit import clean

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
        rows, self.plan, _, self.final, errors = analyze(BOOK)
        self.load_cards()
        self.load_runs()
        self.calculate_observations()
        self.load_reviews(rows, errors)

    def load_cards(self):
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

    def load_runs(self):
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

    def calculate_observations(self):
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

    def load_reviews(self, rows, errors):
        self.review = by_id(csv_rows(DATA / "review.csv"))
        # HTML reviews are a fixed historical sample, not the current disagreements.
        self.archive_review = {i for i in self.review if i.startswith("S")}
        self.new = set(self.review) - self.archive_review
        self.matches = compare(self.final, self.final, self.labels)
        self.cross = compare(self.new, self.review, self.labels)
        self.pairs = by_id(csv_rows(DATA / "resolved-199.csv"))
        self.dual = set(self.final)
        archive = by_id(csv_rows(DATA / "blind/archive-119.csv"))
        december = by_id(csv_rows(DATA / "blind/panel-B-80.csv"))
        require(self.dual == archive.keys() and self.pairs.keys() == archive.keys() | december.keys(),
                "Состав двух выборок изменился")
        originals = {row["ID строки"]: row for row in rows}
        reasons = {e["ID строки"]: e["Доказательство / причина"] for e in errors}
        self.ratings = {}
        for letter in "ab":
            self.ratings[letter] = {
                k: dict(service=v["service_" + letter], condition=clean(v["condition_" + letter]))
                for k, v in self.pairs.items()
            }
        a, b = self.ratings.values()
        self.agreement = compare(self.dual, a, b)
        self.overall = compare(self.pairs, a, b)
        for k, ref in (archive | december).items():
            v = self.pairs[k]
            require(all(v[col] == ref[col] for col in ("scenario_id", "platform", "constraint", "query")), k)
            require((pair(a[k]) != pair(b[k])) == bool(v["decision_reason"].strip()), k)
            result = (v["service"], clean(v["condition"]))
            require(result in (pair(a[k]), pair(b[k])) and v["evidence"].strip(), k)
            for source in (a, b):
                service, condition = pair(source[k])
                allowed = {""} if ref["constraint"] == "Без условия" else {"да", "нет", "unknown"}
                require(service in {"0", "1", "2", "unknown"} and condition in allowed, k)
            if k in archive:
                require(pair(self.final[k]) == result and
                        reasons.get(k, "") == v["decision_reason"], k)
                for letter, source in zip("AB", (a, b)):
                    require(pair(source[k]) == tuple(clean(originals[k][col + letter])
                            for col in ("Услуга ", "Условие ")), k)

    def manual_relevance(self, period, platform):
        """Use adjudicated manual pairs only; report coverage for selected positions."""
        reviewed = []
        total = 0
        unavailable = 0
        for key, run in self.chosen.items():
            if key[:2] != (period, platform):
                continue
            if run["status"] not in ("ok", "empty"):
                unavailable += 1
                continue
            for rid in run["organic_top5"]:
                if rid in ("empty", "unknown"):
                    continue
                total += 1
                if rid not in self.pairs:
                    continue
                row = self.pairs[rid]
                manual = {**self.labels[rid], "service": row["service"], "condition": clean(row["condition"])}
                reviewed.append(bounds(manual))
        n = len(reviewed)
        relevance = interval([sum(v[j] for v in reviewed) / n for j in (0, 1)]) if n else "—"
        return [platform, period, total, n, relevance, unavailable]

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
        require(len(self.final) == 119 and len(self.archive_review) == 17 and len(self.new) == 36,
                "Размер архивной выборки")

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
            self.agreement == (117, 24, 111)
            and self.overall == (194, 60, 184)
            and self.cross == (29, 14, 26),
            "Сверка оценок",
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
