"""Локальный замер C++ обработчика №5 на подтверждённых декабрьских выдачах."""

import argparse
import csv
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from december import Report, ROOT, csv_rows, require


def execute(exe, folder, parts):
    folder.mkdir(exist_ok=True)
    args = list(map(str, [exe, folder / "history.sqlite", folder, *parts]))
    start = time.perf_counter_ns()
    pid = os.posix_spawn(args[0], args, os.environ)
    _, status, usage = os.wait4(pid, 0)
    elapsed = (time.perf_counter_ns() - start) / 1e6
    require(status == 0, "Ошибка обработчика")
    peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return round(elapsed, 3), peak


def outputs(folder):
    return [(folder / f).read_bytes() for f in ("daily.csv", "changes.csv")]


def measure(target):
    require(sys.platform.startswith(("darwin", "linux")), "Для замера нужен macOS или Linux")
    report = Report()
    report.validate_snapshot()
    source = ROOT / "handler/main.cpp"
    target.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        exe = tmp / "handler"
        subprocess.run(["c++", "-std=c++17", "-O2", source, "-lsqlite3", "-o", exe], check=True)
        snapshots = list(report.history())
        days = sorted({r["date"] for r in snapshots})
        parts = []
        for day in days:
            path = tmp / (day + ".jsonl")
            with path.open("w", encoding="utf-8") as f:
                for r in snapshots:
                    if r["date"] == day:
                        print(json.dumps(r, ensure_ascii=False), file=f)
            parts.append(path)
        # One date, the complete history, and an append to a preloaded database.
        samples = {name: [] for name in ["day", "all", "append"]}
        for rep in range(8):
            base = tmp / str(rep)
            base.mkdir()
            step = base / "incremental"
            one = execute(exe, base / "day", parts[-1:])
            full = execute(exe, base / "all", parts)
            execute(exe, step, parts[:-1])
            update = execute(exe, step, parts[-1:])
            require(outputs(step) == outputs(base / "all"), "Отличается инкрементальная обработка")
            execute(exe, step, parts[-1:])
            require(outputs(step) == outputs(base / "all"), "Повторный импорт изменил результат")
            if rep:
                for name, pair in zip(samples, [one, full, update]):
                    samples[name].append(pair)
        # The handler compares adjacent calendar dates; independently check each pair.
        ids = {
            (r["date"], r["platform"], r["scenario_id"]): set(r["performers"]) for r in snapshots
        }
        prev = {}
        expected = {}
        for (day, p, s), people in sorted(ids.items()):
            if (p, s) in prev:
                before, old = prev[p, s]
                expected[day, before, p, s] = (len(old & people), len(old | people))
            prev[p, s] = (day, people)
        changes = csv_rows(step / "changes.csv")
        actual = {
            (r["day"], r["previous_day"], r["platform"], r["scenario"]): (
                int(r["common"]),
                int(r["total"]),
            )
            for r in changes
        }
        require(len(changes) == len(expected) and actual == expected, "Не совпадают пары Жаккара")
        daily = csv_rows(step / "daily.csv")
        counts = Counter((d, p) for d, p, s in ids)
        require(
            {(r["day"], r["platform"]): int(r["attempts"]) for r in daily} == counts,
            "Число снимков",
        )
        require(
            sum(int(r["duplicate_positions"]) for r in daily)
            == sum(5 - len(x) for x in ids.values()),
            "Дубли",
        )
        for name in ["daily.csv", "changes.csv"]:
            (target / name).write_bytes((step / name).read_bytes())
        out = dict(
            system=platform.platform(),
            compiler=subprocess.check_output(["c++", "--version"], text=True).splitlines()[0],
            source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            input_sha256=hashlib.sha256(b"".join(p.read_bytes() for p in parts)).hexdigest(),
            days=days,
            rows=len(snapshots),
            last=sum(r["date"] == days[-1] for r in snapshots),
            pairs=len(changes),
            samples=samples,
        )
        (target / "timing.json").write_text(
            json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        for name, rows in samples.items():
            print(
                name, statistics.median(x[0] for x in rows), "ms", max(x[1] for x in rows), "bytes"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, nargs="?", default=ROOT / "dashboard-output" / "measure"
    )
    measure(parser.parse_args().output)
