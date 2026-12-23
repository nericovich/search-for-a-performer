import requests
from pathlib import Path
from capture_outbox import PendingPayload


class SearchApiClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
        })

    def _raise_for_status(self, resp: requests.Response, action: str) -> None:
        if not resp.ok:
            try:
                detail = resp.json().get("detail", resp.text)
            except Exception:
                detail = resp.text
            raise RuntimeError(f"{action}: HTTP {resp.status_code} — {detail}")

    def check_auth(self) -> dict:
        resp = self.session.get(f"{self.base_url}/v1/me", timeout=30)
        self._raise_for_status(resp, "Ошибка проверки токена (/v1/me)")
        return resp.json()

    def send_capture(self, payload: dict) -> dict:
        pending = PendingPayload.for_id(payload["capture_id"])
        body = pending.prepare(payload)
        resp = self.session.post(
            f"{self.base_url}/v1/captures",
            data=body,
            headers={"Content-Type": "application/json"},
            timeout=60,
        )
        self._raise_for_status(resp, "Ошибка отправки прогона (/v1/captures)")
        result = resp.json()
        pending.clear()
        return result

    def upload_serp_screenshot(self, run_id: str, screenshot_path: Path | str) -> dict:
        """Загружает общий PNG-скриншот выдачи для прогона POST /v1/captures/{run_id}/screenshot."""
        path = Path(screenshot_path)
        if not path.exists():
            raise FileNotFoundError(f"Файл скриншота выдачи не найден: {path}")

        data = path.read_bytes()
        resp = self.session.post(
            f"{self.base_url}/v1/captures/{run_id}/screenshot",
            headers={"Content-Type": "image/png"},
            data=data,
            timeout=60,
        )
        self._raise_for_status(resp, f"Ошибка загрузки скриншота выдачи для {run_id}")
        return resp.json()

    def upload_card_photo(self, row_id: str, photo_path: Path | str, source_url: str | None = None) -> dict:
        path = Path(photo_path)
        if not path.exists():
            raise FileNotFoundError(f"Файл фото карточки не найден: {path}")

        headers = {"Content-Type": "application/octet-stream"}
        if source_url:
            headers["X-Photo-Source"] = source_url

        data = path.read_bytes()
        resp = self.session.post(
            f"{self.base_url}/v1/cards/{row_id}/photos",
            headers=headers,
            data=data,
            timeout=60,
        )
        self._raise_for_status(resp, f"Ошибка загрузки фото карточки для {row_id}")
        return resp.json()

    def publish_note(self, row_id: str, note_text: str) -> dict:
        import uuid
        draft_id = str(uuid.uuid4())
        resp_create = self.session.post(
            f"{self.base_url}/v1/cards/{row_id}/drafts",
            json={"draft_id": draft_id, "changes": {"note": note_text}},
            timeout=30,
        )
        self._raise_for_status(resp_create, f"Ошибка создания черновика для {row_id}")
        edit_version = resp_create.json()["edit_version"]

        resp_pub = self.session.post(
            f"{self.base_url}/v1/drafts/{draft_id}/publish",
            json={"edit_version": edit_version},
            timeout=30,
        )
        self._raise_for_status(resp_pub, f"Ошибка публикации пометки для {row_id}")
        return resp_pub.json()