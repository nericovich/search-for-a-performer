import uuid
import requests
from pathlib import Path


class SearchApiClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {token}",
        }

    def check_auth(self) -> dict:
        resp = requests.get(f"{self.base_url}/v1/me", headers=self.headers, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def send_capture(self, payload: dict) -> dict:
        """Отправляет прогон сценария (POST /v1/captures). Возвращает ответ с row_id."""
        resp = requests.post(
            f"{self.base_url}/v1/captures",
            headers={**self.headers, "Content-Type": "application/json"},
            json=payload,
            timeout=60,
        )
        if not resp.ok:
            raise RuntimeError(f"API {resp.status_code} ({resp.url}): {resp.text}")
        return resp.json()

    def upload_card_photo(self, row_id: str, photo_path: Path, source_url: str) -> dict:
        """Загружает скриншот карточки (POST /v1/cards/{row_id}/photos)."""
        headers = {
            **self.headers,
            "Content-Type": "application/octet-stream",
            "X-Photo-Source": source_url,
        }
        with open(photo_path, "rb") as f:
            resp = requests.post(
                f"{self.base_url}/v1/cards/{row_id}/photos",
                headers=headers,
                data=f,
                timeout=60,
            )
        if not resp.ok:
            raise RuntimeError(f"API {resp.status_code} ({resp.url}): {resp.text}")
        return resp.json()

    def publish_note(self, row_id: str, note: str) -> None:
        """Создаёт и публикует черновик с комментарием ('Реклама' или 'Продвинуто')."""
        draft_id = str(uuid.uuid4())
        r_create = requests.post(
            f"{self.base_url}/v1/cards/{row_id}/drafts",
            headers={**self.headers, "Content-Type": "application/json"},
            json={"draft_id": draft_id, "changes": {"note": note}},
            timeout=20,
        )
        if not r_create.ok:
            raise RuntimeError(f"API {r_create.status_code} ({r_create.url}): {r_create.text}")
        edit_version = r_create.json()["edit_version"]

        r_pub = requests.post(
            f"{self.base_url}/v1/drafts/{draft_id}/publish",
            headers={**self.headers, "Content-Type": "application/json"},
            json={"edit_version": edit_version},
            timeout=20,
        )
        if not r_pub.ok:
            raise RuntimeError(f"API {r_pub.status_code} ({r_pub.url}): {r_pub.text}")