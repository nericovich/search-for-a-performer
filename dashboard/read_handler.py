"""Read the streaming handler's CSV exports for the standalone dashboard."""
import csv
import json
import sys
from pathlib import Path


def records(path, columns):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != columns.split():
            raise ValueError(f"{path}: неожиданные колонки")
        return list(reader)


directory, benchmark, source = sys.argv[1:]
daily, changes, timings = [], [], []
if directory:
    root = Path(directory)
    daily = records(root / "daily.csv", "day platform attempts empty load_errors parse_errors availability mean_length duplicate_positions")
    changes = records(root / "changes.csv", "day previous_day platform scenario common total jaccard")
if benchmark:
    for row in records(Path(benchmark), "mode input_snapshots elapsed_ms peak_rss_bytes"):
        timings.append(dict(scope=row["mode"], seconds=float(row["elapsed_ms"]) / 1000,
                            peak_mib=int(row["peak_rss_bytes"]) / 2**20,
                            source=f"{source}, входных снимков: {row['input_snapshots']}"))
print(json.dumps(dict(daily=daily, changes=changes, timings=timings, source=source), allow_nan=False))
