"""Normalize all captures available through the API and verify each publication."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError

from read_s019 import api_reader, finish, id_path, prepare, publish


def retry(operation, *args):
    for delay in (0, 1, 3, 8):
        if delay:
            time.sleep(delay)
        try:
            return operation(*args)
        except HTTPError as exc:
            if delay == 8 or exc.code not in (429, 500, 502, 503, 504):
                raise
            exc.close()
        except (URLError, TimeoutError, ConnectionError):
            if delay == 8:
                raise


def list_captures(get):
    entries = {}
    offset = 0
    while True:
        page = json.loads(get(f"/v1/captures?limit=100&offset={offset}"))
        rows = page if isinstance(page, list) else page.get("items", page.get("captures"))
        for entry in rows:
            run_id = entry["run_id"]
            if not run_id or run_id in entries:
                raise ValueError("Missing or repeated run_id in capture index")
            entries[run_id] = entry
        if len(rows) < 100:
            return entries
        offset += len(rows)


def process(run_id, token, binary, metadata, output):
    read = api_reader(token)

    def get(path):
        return retry(read, path)

    work = Path(tempfile.mkdtemp(prefix="capture-", dir=output)) / "input"
    metrics = {"run_id": run_id, "work": str(work)}
    try:
        capture = json.loads(get("/v1/captures/" + id_path(run_id)))
        if capture["run_id"] != run_id or capture["scenario_version"] != 1:
            raise ValueError("Unexpected capture ID or scenario version")
        metrics["snapshots"] = sum(bool(row.get("snapshot_id")) for row in capture["results"])
        summary = prepare(get, metadata, work, capture)
        bundle = finish(binary, work, summary, report_progress=False)
        if summary["cards_written"] != metrics["snapshots"]:
            raise ValueError("Normalized card count differs from stored snapshot count")
        metrics["version"] = retry(publish, bundle, token)
        metrics["cards"] = summary["cards_written"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        metrics["error"] = str(exc)
        if isinstance(exc, HTTPError):
            try:
                metrics["detail"] = json.loads(exc.read(4096)).get("detail")
            except (ValueError, AttributeError):
                pass
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--sample", action="store_true", help="process one capture of each source, platform and status")
    args = parser.parse_args()
    token = os.environ.get("PUBLISHER_TOKEN")
    if not token:
        parser.error("PUBLISHER_TOKEN is required")
    if args.workers < 1:
        parser.error("--workers must be positive")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    get = api_reader(token)
    entries = list_captures(lambda path: retry(get, path))
    requested = list(entries)
    if args.sample:
        sample = {}
        for run_id, row in entries.items():
            sample.setdefault((run_id.split(":")[0], row["platform"], row["status"]), run_id)
        requested = list(sample.values())
    manifest = args.output / "manifest.jsonl"
    succeeded = {}
    if manifest.exists():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if "version" in entry:
                succeeded[entry["run_id"]] = entry
    pending = [run_id for run_id in requested if run_id not in succeeded]
    print(f"Запусков в очереди: {len(pending)} из {len(requested)}", flush=True)
    failures = 0
    with manifest.open("a", encoding="utf-8") as log, ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(process, run_id, token, args.binary, args.metadata, args.output)
                   for run_id in pending}
        for completed, future in enumerate(as_completed(futures), 1):
            record = future.result()
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
            log.flush()
            if "error" in record:
                failures += 1
                print("ОШИБКА", record["run_id"], record["error"], record.get("detail", ""), flush=True)
            else:
                succeeded[record["run_id"]] = record
            if completed % 20 == 0 or completed == len(pending):
                print(f"Обработано {completed}/{len(pending)}, ошибок {failures}", flush=True)
    verified = [succeeded[run_id] for run_id in requested if run_id in succeeded]
    print(f"Проверено выдач: {len(verified)}/{len(requested)}. Карточек: {sum(r['cards'] for r in verified)}.", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
