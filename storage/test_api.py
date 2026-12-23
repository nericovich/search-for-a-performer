"""Integration check in a private schema on a disposable PostgreSQL instance."""
import io
import os
from pathlib import Path
import secrets
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from api import app
from auth import token_digest
from store import connect

ROOT = Path(__file__).parent


def check():
    token = "sq_" + secrets.token_urlsafe(32)
    with connect() as db:
        db.execute((ROOT / "schema.sql").read_text())
        for _ in range(2):
            for migration in sorted((ROOT / "migrations").glob("*.sql")):
                db.execute(migration.read_text())
        db.execute("INSERT INTO scenarios (code,version,query,city) VALUES ('S001',1,'test','СПб')")
        db.execute("INSERT INTO api_tokens (id,subject,role,token_digest) VALUES (%s,'test','publisher',%s)",
                   (uuid4(), token_digest(token)))

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        path = "/v1/captures"
        assert client.get(path).status_code == 401
        client.headers["Authorization"] = "Bearer " + token
        capture = dict(capture_id=str(uuid4()), batch_id=str(uuid4()), scenario="S001",
                       platform="Профи.ру", slice="Первый", status="ok",
                       collected_at="2026-12-11T23:00:00+03:00",
                       results=[dict(position=1, is_ad=False, url="https://example.org/a",
                                     card=dict(html="<p>test</p>", json_text="{}"))],
                       organic_top5=[dict(position=1, state="filled", result_position=1)])
        response = client.post(path, json=capture)
        assert response.status_code == 201, response.text
        assert client.post(path, json=capture).status_code == 200
        run = response.json()["run_id"]
        path += "/" + run
        versions = path + "/normalizations"
        version = versions + "/v1"
        bundle = {"run_id": run, "reports": {}}
        assert client.put(version, json=bundle).status_code == 201
        assert client.put(version, json=bundle).status_code == 200
        assert client.put(version, json={}).status_code == 409
        assert client.put(version, json=42).status_code == 422
        assert client.put(version, content=b"bad").status_code == 415
        png = io.BytesIO()
        Image.new("RGB", (32, 32)).save(png, "PNG")
        with patch("photos.s3_client"), patch("photos.save_media", return_value=("test", "key", "", 0)) as save:
            for status in (201, 200):
                image = client.post(path + "/screenshot", content=png.getvalue(),
                                    headers={"Content-Type": "image/png"})
                assert image.status_code == status, image.text
            save.assert_called_once()
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        assert client.get(path).json()["media"][0]["id"] == image.json()["id"]
        assert client.put(version, json=bundle).status_code == 403
        assert client.get(version).json() == bundle
        assert client.get(versions).json()[0]["created_by"] == "test"
        assert client.get(versions + "/missing").status_code == 404


if __name__ == "__main__":
    if not os.getenv("POSTGRES_HOST") or not __debug__:
        raise SystemExit("Set POSTGRES_HOST to a test server and run without -O")
    schema = "test_" + uuid4().hex
    with connect(autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {schema}")
        try:
            with patch.dict(os.environ, PGOPTIONS=f"-c search_path={schema}", API_TOKEN=secrets.token_hex()):
                check()
        finally:
            db.execute(f"DROP SCHEMA {schema} CASCADE")
    print("PostgreSQL migrations, capture, normalization, access and screenshot checks passed")
