"""Run with python3 test_acceptance.py /path/to/normalize_cards."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(sys.argv.pop(1)).resolve()


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cards = self.root / "cards"
        self.cards.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()
        self.table("markup", [
            ["row_id", "scenario_id", "slice", "platform", "planned_position"],
            ["good", "S001", "Первый", "Яндекс Исполнители", 1],
        ])
        self.table("scenarios", [
            ["scenario_id", "planned_query", "query_type", "target", "condition"],
            ["S001", "ремонт", "услуга", "машина", "без условия"],
        ])

    def table(self, name, rows):
        with (self.root / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)

    def card(self, name, id_, omit=None):
        row = dict(row_id=id_, url="https://example.org/", collected_at="t", extracted_text="Текст")
        if omit:
            del row[omit]
        (self.cards / (name + ".json")).write_text(json.dumps(row))

    def normalize(self, expected):
        result = subprocess.run([BINARY, self.root, self.root, self.out], capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stderr

    def test_filter_before_join(self):
        self.card("a-copy", "good")
        self.card("good", "good")
        self.card("z-copy", "good")
        self.card("foreign", "someone-else")
        self.card("incomplete", "incomplete", omit="extracted_text")
        (self.cards / "broken.json").write_text("{")
        err = self.normalize(1)
        for name in ["a-copy", "z-copy", "foreign", "incomplete", "broken"]:
            self.assertIn(name + ".json:", err)
        rows = [json.loads(s) for s in (self.out / "cards.jsonl").read_text().splitlines()]
        self.assertEqual([r["row_id"] for r in rows], ["good"])
        self.assertIsNone(rows[0]["name"])
        self.assertIsNone(rows[0]["description"])
        self.assertIsNone(rows[0]["html_path"])
        self.assertIsNone(rows[0]["png_path"])
        self.assertEqual(rows[0]["scenario_id"], "S001")

    def test_yandex_profile_sources(self):
        self.card("good", "good")
        (self.cards / "good.png").touch()
        html = self.cards / "good.html"
        business = {"@type": "LocalBusiness", "name": "Мастер", "description": "Текст\nпрофиля"}
        faq = {"@type": "FAQPage", "name": "Вопросы", "description": "Подсказка"}
        crumbs = {"@type": "BreadcrumbList", "name": "Навигация"}
        def extract(nodes, canonical="https://example.org/"):
            html.write_text(f'<link rel="canonical" href="{canonical}">' +
                            "".join('<script type="application/ld+json">' + json.dumps(n) +
                                    '</script>' for n in nodes))
            err = self.normalize(0)
            if canonical != "https://example.org/":
                self.assertIn(f"good.html: canonical URL mismatch: HTML={canonical} JSON=https://example.org/", err)
            row = json.loads((self.out / "cards.jsonl").read_text())
            self.assertEqual(row["url"], "https://example.org/")
            self.assertEqual(row["extracted_text"], "Текст")
            self.assertEqual(row["row_id"], "good")
            return row["name"], row["description"]
        self.assertEqual(extract([faq, crumbs, business]), ("Мастер", "Текст\nпрофиля"))
        self.assertEqual(extract([business], canonical="https://example.org/other"), (None, None))
        del business["description"]
        self.assertEqual(extract([{"@graph": [business, faq]}]), ("Мастер", None))
        self.assertEqual(extract([faq, crumbs]), (None, None))
        self.assertEqual(extract([business, business]), (None, None))

    def test_completeness_with_misnamed_card(self):
        planned = "S001-1-1-1"
        self.table("markup", [
            ["row_id", "scenario_id", "slice", "platform", "planned_position"],
            [planned, "S001", "Первый", "Яндекс Исполнители", 1],
        ])
        missing = self.out / "missing_first_slice.jsonl"
        self.normalize(0)
        self.assertEqual(json.loads(missing.read_text())["reason"], "file_absent")

        self.card("copy", planned)
        self.assertIn("copy.json: row_id differs from filename", self.normalize(1))
        self.assertEqual((self.out / "cards.jsonl").read_bytes(), b"")
        row = json.loads(missing.read_text())
        self.assertEqual((row["row_id"], row["reason"]), (planned, "card_rejected"))

        self.card(planned, planned)
        self.normalize(1)
        self.assertEqual(json.loads((self.out / "cards.jsonl").read_text())["row_id"], planned)
        self.assertEqual(missing.read_bytes(), b"")

    def test_blocked_second_report(self):
        first = self.out / "cards.jsonl"
        previous = b'{"old":true}\r\n'
        first.write_bytes(previous)
        second = self.out / "missing_first_slice.jsonl"
        second.mkdir()
        self.assertIn(str(second), self.normalize(2))
        self.assertEqual(first.read_bytes(), previous)
        second.rmdir()
        second.write_bytes(b"old second report")
        second.chmod(0o444)
        if not os.access(second, os.W_OK):  # privileged users can write mode 0444
            self.assertIn(str(second), self.normalize(2))
            self.assertEqual(first.read_bytes(), previous)
            self.assertEqual(second.read_bytes(), b"old second report")

    def test_staging_failure_and_retry(self):
        # Start with ordinary reports, migrate them, then fail on the inactive slot.
        first = self.out / "cards.jsonl"
        second = self.out / "missing_first_slice.jsonl"
        for p in (first, second):
            p.write_text("legacy")
        self.card("good", "good")
        for ext in ("html", "png"):
            (self.cards / ("good." + ext)).touch()
        self.normalize(0)
        before = [p.read_bytes() for p in (first, second)]
        state = self.out / ".card-reports"
        inactive = state / ("a" if (state / "current").readlink().name == "b" else "b")
        blocked = inactive / second.name
        blocked.unlink()
        blocked.mkdir()
        self.assertIn(str(blocked), self.normalize(2))
        self.assertEqual([p.read_bytes() for p in (first, second)], before)
        blocked.rmdir()
        self.normalize(0)
        self.assertEqual([p.read_bytes() for p in (first, second)], before)


if __name__ == "__main__":
    unittest.main()
