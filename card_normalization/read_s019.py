"""Select S019, download documents, normalize locally and optionally publish."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from capture_api import (
    api_reader,
    download_capture,
    fetch_capture,
    list_captures,
    publish,
)
from local_capture import finish, prepare_local

TARGET = "S019-1-1-4"
CONTEXT = {"scenario": "S019", "platform": "Яндекс Исполнители", "slice": "Первый"}


def select_capture(get):
    matches = []
    for run, entry in list_captures(get, CONTEXT["scenario"]).items():
        if any(k in entry and entry[k] != v for k, v in CONTEXT.items()):
            continue
        meta = {**entry, **fetch_capture(get, run)}
        if not all(meta.get(k) == v for k, v in CONTEXT.items()):
            continue
        if any(TARGET in (r.get("row_id"), r.get("legacy_row_id")) for r in meta["results"]):
            matches.append(meta)
    if len(matches) != 1:
        raise ValueError(f"expected exactly one matching capture, found {len(matches)}")
    return matches[0]


def prepare(get, metadata, work, capture=None):
    target = TARGET if capture is None else None
    if capture is None:
        capture = select_capture(get)
    source = download_capture(get, capture, work)
    return prepare_local(source, metadata, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("binary", type=Path)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("new_run_directory", type=Path)
    args = parser.parse_args()
    token = os.environ.get("API_TOKEN")
    if not token:
        parser.exit(2, "API_TOKEN is missing; no API requests made\n")
    work = args.new_run_directory
    summary = prepare(api_reader(token), args.metadata, work)
    bundle = finish(args.binary, work, summary)
    if args.publish:
        token = os.environ.get("PUBLISHER_TOKEN")
        if not token:
            raise ValueError("PUBLISHER_TOKEN is required for publication")
        print(publish(bundle, token))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"read_s019: {exc}")
