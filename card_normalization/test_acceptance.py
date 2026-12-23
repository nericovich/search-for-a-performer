"""Run with python3 test_acceptance.py /path/to/normalize_cards."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import normalize_all
from capture_api import download_capture
from local_capture import finish, prepare_local, reconcile_slots

BINARY = None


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
        result = subprocess.run([BINARY, self.root, self.root, self.out], capture_output=True, text=True, check=False)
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

    def test_yandex_service_catalog_keeps_departure_scope(self):
        url = "https://uslugi.yandex.ru/profile/DanilLisovenko-1740040"
        self.marketplace_card("Яндекс Исполнители", url)
        business = {"@type": "LocalBusiness", "name": "Данил Лисовенко", "description": "О мастере"}
        pump = {"name": "Замена сливного насоса стиральной машины"}
        worker = {"seoid": "1740040", "seoname": "DanilLisovenko-1740040", "occupations": [
            {"name": "Ремонт", "attrs": {"isAbleToDeparture": False}, "specializations": [
                {"name": "Электромонтаж", "attrs": {"isAbleToDeparture": True}, "services": []},
                {"name": "Ремонт стиральных машин", "services": [pump]},
            ]}]}
        other = dict(worker, seoid="999", seoname="Other-999", occupations=[])
        def extract(state):
            (self.cards / "good.html").write_text(
                f'<link rel="canonical" href="{url}"><script type="application/ld+json">' +
                json.dumps(business) + '</script>' + state)
            self.normalize(0)
            row = json.loads((self.out / "cards.jsonl").read_text())
            self.assertEqual((row["name"], row["description"], row["extracted_text"]),
                             ("Данил Лисовенко", "О мастере", "Текст"))
            return row["yandex_service_catalog"]
        def script(items):
            return '<script id="__PRELOADED_STATE__" type="application/json">' + json.dumps(
                {"workers": {"items": items}}) + '</script>'

        catalog = extract(script({"other": other, "selected": worker}))
        self.assertEqual(catalog["seoid"], "1740040")
        occupation, = catalog["occupations"]
        self.assertIs(occupation["is_able_to_depart"], False)
        electrical, washing = occupation["specializations"]
        self.assertIs(electrical["is_able_to_depart"], True)
        self.assertIsNone(washing["is_able_to_depart"])
        self.assertEqual(washing["services"], [dict(name=pump["name"], is_able_to_depart=None)])
        for state in ["", '<script id="__PRELOADED_STATE__">{</script>', script({"wrong": other}),
                      script({"x": worker, "y": worker}), script({"x": dict(worker, seoname="Other-1740040")}),
                      script({"x": dict(worker, occupations={})})]:
            with self.subTest(state=state):
                self.assertIsNone(extract(state))

    def marketplace_card(self, platform, url):
        self.table("markup", [
            ["row_id", "scenario_id", "slice", "platform", "planned_position"],
            ["good", "S001", "Первый", platform, 1],
        ])
        self.card("good", "good")
        path = self.cards / "good.json"
        data = json.loads(path.read_text())
        data["url"] = url
        path.write_text(json.dumps(data))
        (self.cards / "good.png").touch()

    def test_profi_selects_exact_profile(self):
        self.marketplace_card("Профи.ру", "https://profi.ru/?wizardSession=abc&profileId=B&searchTerm=ремонт")
        def block(key):
            return (f'<div class="Profile_desktop_mainBlock__v"><h1 data-testid="profile_prep_name">{key}</h1>'
                    f'<h3 data-shmid="profileAboutTitle">О себе</h3><div class="ui-markdown-text__v">'
                    f'<p>Описание {key}</p></div><a href="/profile/{key}/reviews/" data-shmid="allReviewsLink">'
                    'Отзывы</a></div>')
        for marker in ("data-shmid", "data-testid"):
            for keys, expected in [("AB", ("B", "Описание B")), ("AA", (None, None)), ("BB", (None, None))]:
                with self.subTest(marker=marker, keys=keys):
                    html = "".join(block(k) for k in keys).replace("data-shmid", marker)
                    (self.cards / "good.html").write_text(html)
                    err = self.normalize(0)
                    row = json.loads((self.out / "cards.jsonl").read_text())
                    self.assertEqual((row["name"], row["description"]), expected)
                    self.assertEqual(row["profile_id"], "B")
                    self.assertTrue(row["source_search_term_matches_plan"])
                    if expected[0] is None:
                        self.assertIn("good.html", err)

    def test_profi_rejects_conflicting_search_terms(self):
        self.marketplace_card("Профи.ру", "https://profi.ru/?profileId=A&searchTerm=ремонт&searchTerm=другое")
        (self.cards / "good.html").write_text("<html></html>")
        self.assertIn("conflicting searchTerm", self.normalize(1))
        row = json.loads((self.out / "cards.jsonl").read_text())
        self.assertIsNone(row["source_search_term_matches_plan"])

    def test_unknown_platform_does_not_apply_profile_rules(self):
        self.marketplace_card("Тест", "https://example.org/item_123?profileId=B&searchTerm=test")
        (self.cards / "good.html").write_text("<html></html>")
        self.normalize(0)
        row = json.loads((self.out / "cards.jsonl").read_text())
        for field in ("profile_id", "listing_id", "source_search_term", "name", "yandex_service_catalog"):
            self.assertIsNone(row[field])

    def test_avito_uses_listing_without_seller_id(self):
        self.marketplace_card("Авито Услуги", "https://www.avito.ru/spb/uslugi/remont_123?from=5")
        buyer = {"item": {"id": 123, "title": "Ремонт", "description": "<p>По записи</p>"},
                 "seller": {"name": "Мастер"}, "currentUserId": 999}
        for item_id in (123, 124):
            buyer["item"]["id"] = item_id
            state = {"loaderData": {"catalog-or-main-or-item": {"buyerItem": buyer}}}
            (self.cards / "good.html").write_text(
                '<script>window.__staticRouterHydrationData = JSON.parse(' +
                json.dumps(json.dumps(state)) + ');</script>')
            err = self.normalize(0)
            row = json.loads((self.out / "cards.jsonl").read_text())
            self.assertEqual(row["listing_id"], "123")
            self.assertIsNone(row["seller_id"])
            self.assertIsNone(row["name"])
            if item_id == 123:
                self.assertEqual((row["listing_title"], row["description"], row["seller_name"]),
                                 ("Ремонт", "По записи", "Мастер"))
            else:
                self.assertIn("buyerItem.item.id", err)
                self.assertTrue(all(row[k] is None for k in ("listing_title", "description", "seller_name")))

    def test_avito_explicit_closed_listing(self):
        self.marketplace_card("Авито Услуги", "https://www.avito.ru/spb/uslugi/remont_123")
        html = self.cards / "good.html"
        self.normalize(1)
        report = self.out / "cards.jsonl"
        self.assertIsNone(json.loads(report.read_text())["listing_unavailability_reason"])
        for message, item, expected in [
            ("Объявление закрыто.", "123", "listing_closed"),
            ("Объявление закрыто.", "999", None),
            ("Страница не найдена.", "123", None),
        ]:
            route = {"type": "notFound", "message": message, "location": {"pathname": "/spb/remont_" + item}}
            state = {"loaderData": {"catalog-or-main-or-item": route}}
            html.write_text('<script>window.__staticRouterHydrationData = JSON.parse(' +
                            json.dumps(json.dumps(state)) + ');</script>')
            self.normalize(0)
            row = json.loads(report.read_text())
            self.assertEqual(row["listing_unavailability_reason"], expected)
            self.assertEqual(row["listing_id"], "123")
            self.assertEqual(row["extracted_text"], "Текст")

    def with_log(self, observations, expected=0, diagnostics=()):
        log = self.root / "search.jsonl"
        log.write_text("".join(json.dumps(o) + "\n" for o in observations))
        proc = subprocess.run([BINARY, self.root, self.root, self.out, log], text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        for message in diagnostics:
            self.assertIn(message, proc.stderr)
        return [json.loads(line) for line in (self.out / "search_results.jsonl").read_text().splitlines()]

    def test_load_error_with_impressions_preserves_publication(self):
        self.card("good", "good")
        (self.cards / "good.html").touch()
        (self.cards / "good.png").touch()
        obs = dict(collection_id="previous", status="ok",
                   impressions=[dict(row_id="good", position_in_results=1, is_ad=False)])
        self.with_log([obs])
        names = ("cards.jsonl", "missing_first_slice.jsonl", "search_results.jsonl")
        before = [(self.out / name).read_bytes() for name in names]
        invalid = dict(collection_id="failed", status="load_error", impressions=[
            dict(position_in_results=i, is_ad=False) for i in range(1, 6)])
        self.with_log([dict(obs, collection_id="replacement"), invalid], expected=2,
                      diagnostics=["search.jsonl:2: load_error"])
        self.assertEqual(before, [(self.out / name).read_bytes() for name in names])

    def test_links_require_accepted_card_in_this_delivery(self):
        self.card("rejected", "rejected", omit="url")
        # good is in the plan but has no file. invented is absent from both.
        ids = ["invented", "good", "rejected", "invented"]
        shows = [dict(row_id=key, display_name=key, position_in_results=i, is_ad=(i == 4))
                 for i, key in enumerate(ids, 1)]
        obs = dict(collection_id="run", status="ok", impressions=shows)
        row, = self.with_log([obs], expected=1, diagnostics=[
            "search.jsonl:1: run: no accepted card for row_id '" + key + "'" for key in ids])
        self.assertEqual([s["display_name"] for s in row["impressions"]], ids)
        self.assertEqual([s["row_id"] for s in row["impressions"]], [None]*4)
        self.assertEqual([s["position_in_results"] for s in row["organic_top5"][:3]], [1, 2, 3])
        self.assertEqual([s["row_id"] for s in row["organic_top5"][:3]], [None]*3)
        self.assertEqual([s["row_id"] for s in row["ads"]], [None])
        self.assertEqual([s["state"] for s in row["organic_top5"][:3]], ["filled"]*3)

    def test_partial_evidence_under_uncertain_status(self):
        shows = [dict(position_in_results=i, is_ad=False) for i in range(1, 6)]
        for status in ["parse_error", "unknown"]:
            obs = dict(collection_id="run", status=status, end_of_results=True)
            partial, = self.with_log([dict(obs, impressions=shows[:2])])
            self.assertEqual(partial["top5_state"], "partial")
            self.assertEqual(partial["organic_top5"][2]["state"], "unknown")
            full, = self.with_log([dict(obs, impressions=shows)])
            self.assertEqual(full["top5_state"], "confirmed")
            self.assertEqual(full["status"], status)

    def test_search_top5_and_unsaved_ads(self):
        shows = [dict(position_in_results=i, is_ad=ad, display_name=name)
                 for i, (name, ad) in enumerate(zip("хАБхВГДЕ", [True, False, False, True] + [False]*4, strict=True), 1)]
        observation = dict(collection_id="run", status="ok", impressions=shows[::-1])
        result, = self.with_log([observation])
        self.assertEqual(result["top5_state"], "confirmed")
        self.assertEqual([i["position_in_results"] for i in result["ads"]], [1, 4])
        self.assertEqual([i["position_in_results"] for i in result["organic_top5"]], [2, 3, 5, 6, 7])
        top = [i for i in result["impressions"] if i["organic_position"] is not None]
        self.assertEqual("".join(i["display_name"] for i in top), "АБВГД")
        self.assertEqual([i["organic_position"] for i in top], [1, 2, 3, 4, 5])
        shows[1]["is_ad"] = None
        partial, = self.with_log([observation])
        self.assertEqual(partial["top5_state"], "partial")
        self.assertTrue(all(i["organic_position"] is None for i in partial["impressions"]))
        observation["impressions"] = shows[2:]
        gap, = self.with_log([observation])
        self.assertEqual(gap["top5_state"], "partial")
        self.assertTrue(all(s["state"] == "unknown" for s in gap["organic_top5"]))

    def test_short_truncated_and_status_without_cards(self):
        shows = [dict(position_in_results=i, is_ad=False) for i in (1, 2, 3)]
        log = [dict(collection_id="short", status="ok", impressions=shows, end_of_results=True),
               dict(collection_id="crop", status="ok", impressions=shows)]
        log.extend(dict(collection_id=s, status=s, impressions=[])
                   for s in ["empty", "load_error", "parse_error", "unknown"])
        rows = self.with_log(log)
        self.assertEqual([r["status"] for r in rows], [r["status"] for r in log])
        self.assertEqual([r["top5_state"] for r in rows],
                         ["confirmed", "partial", "confirmed", "unverified", "unverified", "unverified"])
        for row, tail in zip(rows, ["empty", "unknown", "empty", "unknown", "unknown", "unknown"], strict=True):
            self.assertEqual([v["state"] for v in row["organic_top5"][3:]], [tail, tail])

    def test_repeat_and_closed_listing_in_search(self):
        self.marketplace_card("Авито Услуги", "https://www.avito.ru/spb/uslugi/remont_123")
        route = {"type": "notFound", "message": "Объявление закрыто.", "location": {"pathname": "/spb/remont_123"}}
        state = {"loaderData": {"catalog-or-main-or-item": route}}
        (self.cards / "good.html").write_text('<script>window.__staticRouterHydrationData = JSON.parse(' +
                                              json.dumps(json.dumps(state)) + ');</script>')
        obs = dict(collection_id="av", platform="Авито Услуги", status="ok", impressions=[
            dict(position_in_results=1, row_id="good", is_ad=False),
            dict(position_in_results=2, row_id="good", is_ad=False),
            dict(position_in_results=3, is_ad=True, ad_label="Продвинуто")])
        result, = self.with_log([obs])
        self.assertEqual(result["status"], "ok")
        card = json.loads((self.out / "cards.jsonl").read_text())
        self.assertEqual(card["listing_unavailability_reason"], "listing_closed")
        self.assertIsNone(card["position_in_results"])
        self.assertEqual([i["position_in_results"] for i in card["search_impressions"]], [1, 2])
        self.assertEqual([i["organic_position"] for i in card["search_impressions"]], [1, 2])
        self.assertEqual(result["impressions"][2]["ad_label"], "Продвинуто")
        self.assertIsNone(result["impressions"][2]["is_ad"])
        self.assertEqual(result["top5_state"], "partial")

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


class CapturePipelineTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.work = self.root / "download"
        self.row = "S001-1-2-1"
        self.capture = {
            "scenario": "S001", "slice": "Первый", "platform": "Профи.ру",
            "run_id": "test", "status": "ok",
            "results": [{"position": 1, "row_id": self.row, "is_ad": False, "snapshot_id": "a"}],
            "organic_top5": [
                {"position": i, "state": "unknown", "row_id": None, "result_position": None}
                for i in range(1, 6)
            ],
        }
        self.card = {
            "row_id": self.row, "run_id": "test", "snapshot_id": "a",
            "url": "https://profi.ru/?profileId=B", "collected_at": "t",
            "documents": [{"id": 1, "kind": "html"}, {"id": 2, "kind": "parser_json"}],
        }
        self.docs = {"/v1/documents/1": b"<html></html>", "/v1/documents/2": b'{"extracted_text":"text"}'}
        (self.root / "scenarios.csv").write_text(
            "scenario_id,planned_query,query_type,target,condition\nS001,test,service,machine,no\n"
        )

    def get(self, path):
        if path == "/v1/cards/" + self.row:
            return json.dumps(self.card).encode()
        return self.docs[path]

    def test_download_is_separate_from_local_processing(self):
        source = download_capture(self.get, self.capture, self.work)
        self.assertFalse((self.work / "archive").exists())
        self.assertFalse((self.work / "journal.jsonl").exists())
        self.docs.clear()
        summary = prepare_local(source, self.root)
        bundle = finish(BINARY, self.work, summary, report_progress=False)
        row, = bundle["reports"]["cards.jsonl"]
        self.assertEqual((row["row_id"], row["profile_id"]), (self.row, "B"))

    def test_batch_uses_same_local_pipeline(self):
        self.capture["scenario_version"] = 1
        self.docs["/v1/captures/test"] = json.dumps(self.capture).encode()
        with patch.object(normalize_all, "api_reader", return_value=self.get), \
                patch.object(normalize_all, "publish", return_value="verified") as publish:
            metrics = normalize_all.process("test", "example", BINARY, self.root, self.root)
            self.assertNotIn("error", metrics)
            self.assertEqual(metrics["cards"], 1)
            self.assertEqual(metrics["version"], "verified")
            self.assertEqual(publish.call_args.args[0]["run_id"], "test")
            publish.reset_mock()
            self.docs["/v1/documents/2"] = b"{}"
            failed = normalize_all.process("test", "example", BINARY, self.root, self.root)
            self.assertIn("error", failed)
            publish.assert_not_called()

    def test_checksum_failure_stops_before_normalization(self):
        self.card["documents"][1]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            download_capture(self.get, self.capture, self.work)
        self.assertFalse((self.work / "archive").exists())

    def test_repeated_card_has_distinct_impression_ranks(self):
        self.capture["results"].append({**self.capture["results"][0], "position": 2})
        for slot in self.capture["organic_top5"][:2]:
            slot.update(state="filled", row_id=self.row, result_position=slot["position"])
        source = download_capture(self.get, self.capture, self.work)
        summary = prepare_local(source, self.root)
        bundle = finish(BINARY, self.work, summary, report_progress=False)
        row, = bundle["reports"]["cards.jsonl"]
        self.assertEqual([link["organic_position"] for link in row["search_impressions"]], [1, 2])

    def test_changed_snapshot_is_rejected(self):
        self.capture["results"].append({**self.capture["results"][0], "position": 2, "snapshot_id": "b"})
        with self.assertRaisesRegex(ValueError, "conflicting snapshots"):
            download_capture(self.get, self.capture, self.work)

    def test_uncertain_or_paid_impression_cannot_fill_slot(self):
        self.capture["organic_top5"][0].update(state="filled", row_id=self.row, result_position=1)
        for flag in (None, True):
            with self.subTest(is_ad=flag), self.assertRaisesRegex(ValueError, "Inconsistent source organic"):
                self.capture["results"][0]["is_ad"] = flag
                reconcile_slots(self.capture, {}, {})


if __name__ == "__main__":
    BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
