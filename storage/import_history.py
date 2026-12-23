import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
from itertools import batched
import json
from pathlib import Path, PurePosixPath
import re
import shutil
from tempfile import TemporaryFile
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
from psycopg.types.json import Jsonb

from store import connect, inventory, s3_client, save_media


MOSCOW = ZoneInfo("Europe/Moscow")
HISTORY_DATES = {"2026-11-26", "2026-11-28", "2026-12-03", "2026-12-04"}
SCENARIO = re.compile(r"S\d{3}")


@dataclass(frozen=True)
class Artifact:
    source: str
    member: str
    archive: ZipFile | None = None

    def read(self):
        if self.archive is None:
            return (Path(self.source) / self.member).read_bytes()
        return self.archive.read(self.member)

    @property
    def provenance(self):
        return f"{self.source}:{self.member}"


def archive_catalog(root, stack):
    catalog = defaultdict(list)

    def add(source, member, archive=None):
        path = PurePosixPath(member)
        if path.parent.name in {"cards", "serp"}:
            catalog[f"{path.parent.name}/{path.name}"].append(Artifact(source, member, archive))

    def scan(archive, source):
        for member in sorted(archive.infolist(), key=lambda item: item.filename):
            if member.is_dir() or not member.file_size or member.filename.startswith("__MACOSX/"):
                continue
            if member.filename.lower().endswith(".zip"):
                temp = stack.enter_context(TemporaryFile())
                with archive.open(member) as stream:
                    shutil.copyfileobj(stream, temp)
                nested = stack.enter_context(ZipFile(temp))
                scan(nested, f"{source}/{PurePosixPath(member.filename).name}")
            else:
                add(source, member.filename, archive)

    for path in sorted(root.glob("*.zip")):
        scan(stack.enter_context(ZipFile(path)), path.name)
    if (root / "cards").is_dir():
        for folder in ("cards", "serp"):
            for path in sorted((root / folder).glob("*")):
                if path.is_file() and path.stat().st_size:
                    add(str(root), path.relative_to(root).as_posix())
    return catalog


def read_plan(workbook_path):
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        scenarios = [row for row in workbook["Сценарии"].values if SCENARIO.fullmatch(str(row[0]))]
        rows = [row for row in workbook["Разметка"].values
                if SCENARIO.fullmatch(str(row[1])) and "S001" <= row[1] <= "S024"]
    finally:
        workbook.close()
    days = defaultdict(set)
    for row in rows:
        if row[6]:
            days[row[1], row[2]].add(str(row[6])[:10])
    if {day for values in days.values() for day in values} != HISTORY_DATES:
        raise ValueError("The workbook does not contain the four expected historical dates")
    if len(scenarios) != 120 or len(rows) != 480 or sum(bool(row[5]) for row in rows) != 475:
        raise ValueError("Expected 120 scenarios and 480 historical rows (475 with URLs)")
    return scenarios, rows, days


def job_key(code, slice_name, platform, day):
    return code, slice_name, platform, day


def make_job(connection, key):
    code, slice_name, platform, day = key
    batch = f"legacy:{day}:{slice_name}"
    connection.execute(
        "INSERT INTO crawl_batches VALUES (%s, 'archive', %s, %s) ON CONFLICT DO NOTHING",
        (batch, day, slice_name),
    )
    return connection.execute(
        """
        INSERT INTO crawl_jobs (batch_id, scenario_id, platform)
        SELECT %s, id, %s FROM scenarios WHERE code = %s AND version = 1
        ON CONFLICT (batch_id, scenario_id, platform) DO UPDATE SET platform = EXCLUDED.platform
        RETURNING id
        """,
        (batch, platform, code),
    ).fetchone()["id"]


def make_run(connection, job_id, path):
    run_id = f"legacy:{PurePosixPath(path).stem}"
    collected = datetime.strptime(PurePosixPath(path).stem[-15:], "%Y%m%d_%H%M%S")
    connection.execute(
        """
        INSERT INTO search_runs (id, job_id, collected_at, source_path, status)
        VALUES (%s, %s, %s, %s, 'unknown') ON CONFLICT DO NOTHING
        """,
        (run_id, job_id, collected.replace(tzinfo=MOSCOW), path),
    )
    connection.execute(
        """
        INSERT INTO organic_top5_slots (run_id, position, state)
        SELECT %s, generate_series(1, 5), 'unknown' ON CONFLICT DO NOTHING
        """,
        (run_id,),
    )
    return run_id


def find_json(catalog, row_id, url, day, serp_path, counters):
    candidates = []
    serp_sources = {artifact.source for artifact in catalog.get(serp_path, [])}
    for artifact in catalog.get(f"cards/{row_id}.json", []):
        raw = artifact.read()
        try:
            parsed = json.loads(raw)
            collected = datetime.fromisoformat(parsed["collected_at"])
            collected = collected.astimezone(MOSCOW) if collected.tzinfo else collected.replace(tzinfo=MOSCOW)
            if parsed["row_id"] == row_id and parsed["url"] == url and collected.date().isoformat() == day:
                candidates.append((artifact, raw, collected))
        except (ValueError, KeyError, TypeError):
            counters["invalid_json_candidates"] += 1
    preferred = [candidate for candidate in candidates if candidate[0].source in serp_sources]
    chosen = preferred or candidates
    if len({raw for _, raw, _ in chosen}) > 1:
        counters["conflicting_cards"] += 1
        print(f"Conflicting archived versions for {row_id}", flush=True)
        return None
    return chosen[0] if chosen else None


def save_document(connection, snapshot, kind, artifact, raw):
    checksum = hashlib.sha256(raw).hexdigest()
    connection.execute(
        """
        INSERT INTO raw_documents (id, snapshot_id, kind, source, body, sha256)
        VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
        """,
        (f"{snapshot}:{kind}", snapshot, kind, artifact.provenance, raw, checksum),
    )


def queue_media(connection, queue, path, artifact, *, run_id=None, snapshot=None):
    media_id = hashlib.sha256(f"{run_id or snapshot}:{path}".encode()).hexdigest()
    kind = "serp_screenshot" if run_id else "card_screenshot"
    connection.execute(
        """
        INSERT INTO media_assets (id, run_id, snapshot_id, kind, source)
        VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
        """,
        (media_id, run_id, snapshot, kind, artifact.provenance if artifact else path),
    )
    if artifact:
        queue[media_id] = artifact


def import_records(connection, scenarios, rows, days, catalog, counters):
    queue = {}
    jobs = {}
    runs = {}
    with connection.transaction():
        for code, _, _, query_type, query, target, condition in scenarios:
            connection.execute(
                """
                INSERT INTO scenarios (code, version, query, query_type, target, constraint_text, city)
                VALUES (%s, 1, %s, %s, %s, %s, 'Санкт-Петербург') ON CONFLICT DO NOTHING
                """,
                (code, query, query_type, target, condition),
            )
        for row in rows:
            row_id, code, slice_name, platform, position, url, collected_day = row[:7]
            day = str(collected_day)[:10] if collected_day else next(iter(days[code, slice_name]))
            date.fromisoformat(day)
            key = job_key(code, slice_name, platform, day)
            if key not in jobs:
                jobs[key] = make_job(connection, key)
            job = jobs[key]
            serp = row[19]
            run = None
            if serp:
                if serp not in runs:
                    runs[serp] = make_run(connection, job, serp)
                    files = catalog.get(serp, [])
                    queue_media(connection, queue, serp, files[0] if files else None, run_id=runs[serp])
                run = runs[serp]
            snapshot = None
            if url:
                snapshot = f"legacy:{row_id}"
                matched = find_json(catalog, row_id, url, day, serp, counters)
                connection.execute(
                    """
                    INSERT INTO card_snapshots (id, platform, url, collected_at)
                    VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO UPDATE
                    SET collected_at = coalesce(card_snapshots.collected_at, EXCLUDED.collected_at)
                    """,
                    (snapshot, platform, url, matched[2] if matched else None),
                )
                if matched:
                    artifact, body, _ = matched
                    save_document(connection, snapshot, "parser_json", artifact, body)
                    for extension, kind in (("html", "html"), ("png", "media")):
                        asset_path = f"cards/{row_id}.{extension}"
                        same_source = [item for item in catalog.get(asset_path, [])
                                       if item.source == artifact.source]
                        if kind == "html" and same_source:
                            save_document(connection, snapshot, kind, same_source[0], same_source[0].read())
                        if kind == "media":
                            queue_media(connection, queue, asset_path, same_source[0] if same_source else None,
                                        snapshot=snapshot)
                else:
                    counters["cards_without_matching_json"] += 1
                    queue_media(connection, queue, f"cards/{row_id}.png", None, snapshot=snapshot)
            connection.execute(
                """
                INSERT INTO search_results (id, job_id, run_id, snapshot_id, legacy_row_id, url, planned_position)
                VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
                """,
                (f"legacy:{row_id}", job, run, snapshot, row_id, url, position),
            )
        # A screenshot can exist without a card URL or a corresponding row link in Excel.
        for (code, slice_name, platform, day), job in jobs.items():
            prefix = f"serp/{code}_{slice_name}_{platform}_{day.replace('-', '')}_".replace(" ", "_")
            for path in catalog:
                if path.startswith(prefix) and path not in runs and path.endswith(".png"):
                    run = make_run(connection, job, path)
                    queue_media(connection, queue, path, catalog[path][0], run_id=run)
    return queue


def upload_media(connection, queue):
    client = s3_client()
    ready = {row["id"] for row in connection.execute(
        "SELECT id FROM media_assets WHERE status = 'ready'",
    )}
    uploaded = 0
    remaining = ((media_id, artifact) for media_id, artifact in queue.items() if media_id not in ready)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for batch in batched(remaining, 6):
            uploads = [(media_id, artifact.provenance, pool.submit(save_media, client, artifact.read()))
                       for media_id, artifact in batch]
            for media_id, source, upload in uploads:
                bucket, key, checksum, size = upload.result()
                connection.execute(
                    """
                    UPDATE media_assets
                    SET bucket = %s, object_key = %s, sha256 = %s, size_bytes = %s, status = 'ready', source = %s
                    WHERE id = %s
                    """,
                    (bucket, key, checksum, size, source, media_id),
                )
                uploaded += 1
                if uploaded % 25 == 0:
                    print(f"Uploaded {uploaded} images", flush=True)
    return uploaded


def main():
    parser = argparse.ArgumentParser(description="Import existing S001–S024 historical captures")
    parser.add_argument("workbook", type=Path)
    parser.add_argument("archive_directory", type=Path)
    parser.add_argument("--upload-media", action="store_true")
    args = parser.parse_args()
    scenarios, rows, days = read_plan(args.workbook)
    counters = Counter()
    with ExitStack() as stack, connect(autocommit=True) as connection:
        catalog = archive_catalog(args.archive_directory, stack)
        run = connection.execute(
            "INSERT INTO processing_runs (stage) VALUES ('history_import') RETURNING id",
        ).fetchone()["id"]
        details = {"archive_paths": len(catalog)}
        try:
            queue = import_records(connection, scenarios, rows, days, catalog, counters)
            if args.upload_media:
                details["uploaded"] = upload_media(connection, queue)
        finally:
            details.update(counters)
            details.update(inventory(connection))
            connection.execute(
                "UPDATE processing_runs SET finished_at = now(), details = %s WHERE id = %s",
                (Jsonb(details), run),
            )
            print(json.dumps(details, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
