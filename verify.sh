#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
node -e 'if (+process.versions.node.split(".")[0] < 24) throw Error("Node.js 24+ required")'
python3 parser/main.py --dry-run --workbook "outputs/Парсинг S025–S120.xlsx" --scenarios S025
python3 parser/api_main.py --dry-run --workbook "outputs/Парсинг S025–S120.xlsx" --scenarios S025
python3 parser/test_api_collection.py
cmake -S card_normalization -B "$work/build"
cmake --build "$work/build" --parallel 4
python3 card_normalization/export_metadata.py outputs/Качество_поиска_—_согласованная_разметка.xlsx "$work/metadata"
python3 card_normalization/test_acceptance.py "$work/build/normalize_cards"
c++ -std=c++17 -O2 -Wall -Wextra handler/main.cpp -lsqlite3 -o "$work/handler"
python3 handler/verify.py "$work/handler"
for test in dashboard/test*.py; do
    python3 "$test"
done
python3 dashboard/december_report.py "$work/report.md"
cmp "$work/report.md" dashboard/итоги.md
python3 dashboard/agreed_report.py outputs/Качество_поиска_—_согласованная_разметка.xlsx "$work/archive.md"
cmp "$work/archive.md" dashboard/результаты.md
python3 dashboard/pdf_report.py "$work/report.pdf"
test -s "$work/report.pdf"
(cd storage && python3 -c 'from api import app
paths = app.openapi()["paths"]
assert {"get", "put"} <= set(paths["/v1/captures/{run_id}/normalizations/{version}"])
assert "post" in paths["/v1/captures/{run_id}/screenshot"]')
echo "Офлайн-проверки пройдены. Проверка с PostgreSQL запускается отдельно по storage/README.md."
