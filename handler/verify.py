"""Reproducible synthetic fixture, independent reference and process measurements."""
import csv
import json
import os
import shutil
import random
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import mean

exe = Path(sys.argv[1]).resolve()
rng = random.Random(5)
samples = []
print("mode,input_snapshots,elapsed_ms,peak_rss_bytes")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    files = []
    for day in range(1, 5):
        rows = []
        for platform in ["demo_A", "demo_B", "demo_C"]:
            for scenario in range(1, 121):
                status = rng.choice(["ok"] * 8 + ["empty", "load_error", "parse_error"])
                ids = [str(rng.randrange(8)) for _ in range(rng.randint(1, 5))] if status == "ok" else []
                rows.append(dict(date=f"2026-12-{day:02}", platform=platform,
                                 scenario_id=f"S{scenario:03}", status=status, performers=ids))
        samples.extend(rows)
        path = root / f"{day}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        files.append(path)

    def run(name, inputs, mode=None):
        args = [exe, root / (name + ".db"), root / name, *inputs]
        start = time.perf_counter()
        proc = subprocess.Popen(args)
        _, code, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(code)
        assert proc.returncode == 0
        if mode:
            peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
            print(f"{mode},{360*len(inputs)},{1000*(time.perf_counter()-start):.2f},{peak}")

    run("warmup", files[:1])
    run("one", files[:1], "one_date")
    run("stream", files[:3], "three_dates")
    run("stream", files[3:], "append_fourth")
    run("batch", files, "four_dates")
    run("stream", files[3:])  # replay
    run("late", files[::-1])  # late arrivals
    for report in ["daily.csv", "changes.csv"]:
        expected = (root / "batch" / report).read_bytes()
        for name in ["stream", "late"]:
            assert (root / name / report).read_bytes() == expected
    def read(name):
        with (root / "batch" / name).open() as f:
            return list(csv.DictReader(f))
    daily = read("daily.csv")
    assert len(daily) == 12
    for r in daily:
        group = [s for s in samples if (s["date"], s["platform"]) == (r["day"], r["platform"])]
        valid = [s["performers"] for s in group if s["status"] in ("ok", "empty")]
        assert int(r["attempts"]) == len(group)
        for column, status in [("empty","empty"),("load_errors","load_error"),("parse_errors","parse_error")]:
            assert int(r[column]) == sum(s["status"] == status for s in group)
        assert abs(float(r["availability"]) - len(valid)/len(group)) < 1e-10
        assert abs(float(r["mean_length"]) - mean(map(len, valid))) < 1e-10
        assert int(r["duplicate_positions"]) == sum(len(v)-len(set(v)) for v in valid)
    previous = {}
    expected = {}
    for s in samples:
        key = s["platform"], s["scenario_id"]
        old = previous.get(key)
        if old and all(row["status"] in ("ok","empty") for row in (old,s)):
            a,b = set(old["performers"]), set(s["performers"])
            expected[s["date"], *key] = old["date"],len(a & b),len(a | b)
        previous[key] = s
    for r in read("changes.csv"):
        day, common, total = expected.pop((r["day"],r["platform"],r["scenario"]))
        assert (r["previous_day"],int(r["common"]),int(r["total"])) == (day,common,total)
        assert abs(float(r["jaccard"])-common/total)<1e-10 if total else r["jaccard"]==""
    assert not expected

    if len(sys.argv) > 2:
        out = Path(sys.argv[2])
        out.mkdir(parents=True, exist_ok=True)
        for filename in ["daily.csv", "changes.csv"]:
            shutil.copyfile(root / "batch" / filename, out / filename)
