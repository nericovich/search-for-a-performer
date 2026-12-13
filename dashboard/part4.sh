#!/usr/bin/env bash
set -euo pipefail

output=${1:-part4.md}
if (( $# )); then shift; fi
workbook='outputs/Качество_поиска_—_согласованная_разметка.xlsx'
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

revision=4d7e3a5755c2a30c310ac51275799ef49f18fc48
for table in daily changes; do
    git show "$revision:handler/real/$table.csv" > "$scratch/$table.csv"
done
source_url="https://github.com/nericovich/search-for-a-performer/tree/$revision/handler/real"
source_text="[Два запуска S025 на Яндекс Исполнителях]($source_url) по запросу «замена ремня привода стиральной машины». Между 23:51:53 и 00:06:39 по Москве прошло 14 минут 46 секунд. Эти запуски проверяют обработку при смене даты и исключены из сравнения срезов за 7–10 дней."

options=(--format json --output "$scratch/data.json")
for archive in "$@"; do
    options+=(--evidence-zip "$archive")
done
node dashboard/build.ts --python python3 --workbook "$workbook" \
    --observations "${S001_LOG:-dashboard/s001.jsonl}" \
    --handler-dir "$scratch" --handler-source "$source_text" \
    "${options[@]}" > /dev/null
python3 dashboard/agreed_report.py "$workbook" "$scratch/agreed.md"
cat dashboard/сверка-позиций.md > "$scratch/overview.md"
echo >> "$scratch/overview.md"
cat dashboard/сводка-api.md >> "$scratch/overview.md"
python3 dashboard/report.py "$scratch/data.json" "$output" \
    --overview "$scratch/overview.md" \
    --appendix dashboard/демо-S019.md --appendix "$scratch/agreed.md" \
    --appendix dashboard/проверка-журнала-S001.md
