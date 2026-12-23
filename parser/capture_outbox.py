"""Durable local capture state; never put the outbox in Git."""
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID


def atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


class PendingCapture:
    def __init__(self, path):
        self.path = path

    @classmethod
    def for_task(cls, workbook, task_key):
        key = hashlib.sha256(f"{workbook.resolve()}|{task_key}".encode()).hexdigest()
        return cls(Path(".capture-outbox") / f"task-{key}.json")

    def load(self):
        return json.loads(self.path.read_text()) if self.path.exists() else None

    def save(self, data):
        if self.path.exists():
            raise RuntimeError("A pending capture already exists")
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, default=str).encode())

    def clear(self):
        self.path.unlink(missing_ok=True)


class PendingPayload(PendingCapture):
    @classmethod
    def for_id(cls, capture_id):
        return cls(Path(".capture-outbox") / f"payload-{UUID(capture_id)}.json")

    def prepare(self, payload):
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        if self.path.exists():
            if self.path.read_bytes() != body:
                raise RuntimeError("Refusing a changed payload for an existing capture ID")
        else:
            atomic_write(self.path, body)
        return body
