"""Офлайн-проверки части 4. Проверка расчётов и контрольной выборки."""

import csv
import tempfile
import unittest
import unittest.mock
import shutil
import participant5
from pathlib import Path
from december import DATA, DAYS, SITES, Report, by_id, csv_rows, jaccard, metrics, score
from december_report import render, review_templates, timing
from panel import overlap_table, paired_jaccard, agreement, read_labels, results, combine, resolved, metric_rows, compare


class DecemberTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = Report()
        cls.r.validate_snapshot()

    def test_resolved_panel(self):
        a, b, final = resolved()
        self.assertEqual(compare(b, a, b), (77, 36, 73))
        self.assertEqual(compare(final, final, self.r.labels), (263, 143, 250))
        base = read_labels(DATA / "panel/panel-A-320-draft.csv", "panel-A-320.csv")
        self.assertEqual(len(base.keys() - a.keys()), 240)
        self.assertTrue(all(final[k] == base[k] for k in base.keys() - a.keys()))
        self.assertEqual(len(metric_rows(self.r, final)), 30)
        with self.assertRaises(ValueError):
            combine(base, a, b, {})
        decisions = by_id(csv_rows(DATA / "panel/decisions.csv"))
        self.assertEqual(len(decisions), 7)
        self.assertEqual(self.r.overall, (194, 60, 184))
        self.assertEqual(self.r.matches, (92, 13, 82))
        self.assertEqual(set(self.r.pairs), self.r.dual | set(a))
        for letter, source in zip("ab", (a, b)):
            for key, row in source.items():
                pair = self.r.pairs[key]
                self.assertEqual(row["service"], pair["service_" + letter])
                self.assertEqual(row["condition"], pair["condition_" + letter].lower())
                self.assertEqual(row["evidence"], pair["evidence_" + letter])
                self.assertEqual(final[key]["service"], pair["service"])
                self.assertEqual(final[key]["condition"], pair["condition"].lower())
                self.assertEqual(decisions.get(key, {}).get("reason", ""), pair["decision_reason"])
        next(iter(decisions.values()))["choice"] = "invalid"
        with self.assertRaises(ValueError):
            combine(base, a, b, decisions)

    def test_control_jaccard(self):
        _, _, final = resolved()
        pairs = paired_jaccard(self.r, final)
        self.assertEqual(len(pairs), 16)
        self.assertEqual(pairs["S068", SITES[0]], (3, 7, 3 / 7))
        self.assertEqual(pairs["S103", SITES[0]], (2, 8, 0.25))
        rows, averages, counts = overlap_table(self.r, final)
        self.assertEqual(len(rows), 8)
        self.assertEqual(averages, ["0,1404", "0,0000"])
        self.assertEqual(counts, [6, 0])
        self.assertTrue(all(row[-2:] == ["0/10", "0,0000"] for row in rows))
        run = self.r.chosen[DAYS[-1], SITES[0], "S068"]
        with unittest.mock.patch.dict(run, {"city": "Другой город"}):
            with self.assertRaisesRegex(ValueError, "изменились условия"):
                paired_jaccard(self.r, final)

    def test_intervals(self):
        def label(s, c):
            return dict(service=s, condition=c, context=("", "", "выезд"))

        labels = {
            "a": label("2", "да"),
            "b": label("unknown", "нет"),
            "c": label("1", "unknown"),
            "d": label("2", "unknown"),
        }
        v = score(["a", "b", "c", "d", "empty"], labels)
        self.assertEqual(v, (1, 2, 3, 4))
        self.assertEqual(metrics([v]), ["20,0%–40,0%", "100,0%", "3/4"])
        self.assertEqual(score(["empty"] * 5, labels), (0, 0, 0, 0))
        self.assertIsNone(score(["unknown"] + ["empty"] * 4, labels))
        self.assertEqual(metrics([]), ["—"] * 3)
        with self.assertRaises(ValueError):
            score(["a", "a", "empty", "empty", "empty"], labels)
        with self.assertRaises(ValueError):
            by_id([dict(row_id="x")] * 2)

    def test_population(self):
        self.assertEqual([sum(k[0] == d for k in self.r.scores) for d in DAYS], [194, 242, 242])
        self.assertEqual(self.r.common[SITES[0]], {f"S{i:03}" for i in range(25, 121)})
        self.assertEqual(
            self.r.summary("20", SITES[0])[3:6], ["42,7%–76,0%", "73,3%–90,0%", "230/600"]
        )
        self.assertEqual(self.r.summary("20", SITES[1], self.r.common[SITES[1]])[3], "1,0%–7,5%")
        self.assertEqual([self.r.changes(p)[-1] for p in SITES], ["0,1283", "0,0093", "0,0000"])
        self.assertEqual(jaccard({1, 2}, {2, 3}), 1 / 3)
        self.assertIsNone(jaccard(set(), set()))

    def test_publication(self):
        self.assertEqual(
            render(self.r), Path(__file__).with_name("итоги.md").read_text(encoding="utf-8")
        )
        self.assertEqual(len(self.r.review), 53)
        self.assertEqual([row[1] for row in timing(self.r)], [242, 678, 242])
        self.assertEqual(
            sum(int(v["duplicate_positions"]) for v in csv_rows(DATA / "daily.csv")), 2
        )
        for k in self.r.review:
            self.assertTrue(self.r.review[k]["quote"] and self.r.review[k]["reason"])

    def test_participant5(self):
        daily, intervals, times = participant5.check(self.r)
        self.assertEqual(sum(r[2] for r in daily), 674)
        self.assertEqual(sum(r[3] for r in daily), 10)
        self.assertEqual(sum(r[2] for r in intervals), 433)
        self.assertEqual(times[1], ["Добавление 20 декабря", 240, "9,220", "3,11"])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "copy"
            shutil.copytree(participant5.FOLDER, folder)
            file = folder / "changes.csv"
            file.write_text(file.read_text().replace(",0.25\n", ",0.75\n", 1))
            with self.assertRaisesRegex(ValueError, "Жаккар"):
                participant5.check(self.r, folder)

    def test_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            review_templates(self.r, out)
            for path in out.glob("*.csv"):
                self.assertEqual(path.read_bytes(), (DATA / "blind" / path.name).read_bytes())
                self.assertTrue(
                    all(
                        not (row["service"] or row["condition"] or row["evidence"])
                        for row in csv_rows(path)
                    )
                )
            files = []
            for name in ["panel-A-320.csv", "panel-B-80.csv"]:
                path = out / name
                with self.assertRaises(ValueError):
                    read_labels(path, name)
                rows = csv_rows(path)
                with path.open("w", encoding="utf-8", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                    writer.writeheader()
                    for row in rows:
                        writer.writerow(
                            dict(
                                row,
                                service="2",
                                condition="" if row["constraint"] == "Без условия" else "да",
                                evidence="test",
                            )
                        )
                files.append(read_labels(path, name))
            self.assertIn("80/80", agreement(*files)[1])
            self.assertEqual(results(self.r, files[0])[-1].count("100,0%"), 60)


if __name__ == "__main__":
    unittest.main()
