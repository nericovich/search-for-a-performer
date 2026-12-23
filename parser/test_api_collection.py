"""Offline regression tests for API collection and the durable outbox."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import requests

from artifact_capturer import capture_card_artifacts
from api_client import SearchApiClient
from api_main import build_organic_top5
from api_platform_scrapers import _extract_provider_id
from capture_outbox import PendingCapture, PendingPayload


class ApiCollectionTest(unittest.TestCase):
    def test_retry_uses_identical_body(self):
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as work:
            os.chdir(work)
            try:
                capture_id = str(uuid4())
                payload = {"capture_id": capture_id, "results": [{"position": 1}]}
                client = SearchApiClient("https://example.invalid", "test")
                client.session.post = Mock(side_effect=requests.Timeout())
                with self.assertRaises(requests.Timeout):
                    client.send_capture(payload)
                original = PendingPayload.for_id(capture_id).path.read_bytes()
                self.assertEqual(json.loads(original), payload)
                with self.assertRaises(RuntimeError):
                    client.send_capture({**payload, "results": []})
                response = Mock(ok=True)
                response.json.return_value = {"run_id": "test"}
                client.session.post = Mock(return_value=response)
                self.assertEqual(client.send_capture(payload), {"run_id": "test"})
                self.assertEqual(client.session.post.call_args.kwargs["data"], original)
                self.assertFalse(PendingPayload.for_id(capture_id).path.exists())
            finally:
                os.chdir(previous)

    def test_task_journal(self):
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as work:
            os.chdir(work)
            try:
                journal = PendingCapture.for_task(Path("book.xlsx"), "Первый|S025|Профи.ру")
                data = {"capture_id": str(uuid4()), "collected_data": {"status": "load_error"}}
                journal.save(data)
                self.assertEqual(journal.load(), data)
                with self.assertRaises(RuntimeError):
                    journal.save(data)
                journal.clear()
                self.assertIsNone(journal.load())
            finally:
                os.chdir(previous)

    def test_actual_organic_positions(self):
        results = [{"position": 1, "is_ad": True}, {"position": 2, "is_ad": False},
                   {"position": 3, "is_ad": True}, {"position": 4, "is_ad": False}]
        top = build_organic_top5(results)
        self.assertEqual([x.get("result_position") for x in top], [2, 4, None, None, None])
        self.assertEqual([x["state"] for x in top], ["filled", "filled", "unknown", "unknown", "unknown"])

    def test_archive_card_keeps_row_id(self):
        with tempfile.TemporaryDirectory() as work:
            page = Mock(viewport_size=None)
            page.goto = AsyncMock()
            page.wait_for_timeout = AsyncMock()
            page.content = AsyncMock(return_value="<html><body>test</body></html>")
            page.screenshot = AsyncMock()
            result = asyncio.run(capture_card_artifacts(page, Path(work), "https://example.invalid/profile/x", "S025-1-1-1"))
            card = json.loads((Path(work) / "cards/S025-1-1-1.json").read_text())
            self.assertEqual(card["row_id"], "S025-1-1-1")
            self.assertEqual(json.loads(result["json_text"]), card)

    def test_provider_id(self):
        self.assertEqual(_extract_provider_id("https://profi.ru/?profileId=abc%2D123&other=1", "Профи.ру"), "abc-123")
        self.assertEqual(_extract_provider_id("https://profi.ru/profile/abc-123/#x", "Профи.ру"), "abc-123")


if __name__ == "__main__":
    unittest.main()
