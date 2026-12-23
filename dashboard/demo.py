"""Portable search demo. Only whitelisted, aggregated fields leave the workspace."""
import argparse
from bisect import bisect_right
from collections import defaultdict
import csv
from datetime import date, datetime
import json
from pathlib import Path

from api_report import BOOK, analyze, bounds, download, evaluate

HERE = Path(__file__).resolve().parent
PARSING = {
    'S019-1-1-4': 'Каталог содержит «Замена сливного насоса стиральной машины». Выезд для этой услуги не указан. Признак выезда относится к электромонтажу.',
    'S019-1-2-5': 'В описании сохранились общий ремонт и платный выезд. В поисковой фразе из ссылки пропущено «на дому».',
    'S019-1-4-3': 'В прайсе извлечена замена сливного насоса, в описании — ремонт стиральных машин с выездом на дом.',
}


def snapshot(path):
    def records(folder):
        return [json.loads(p.read_text(encoding='utf-8')) for p in (path / folder).glob('*.json')]
    captures, cards = records('captures'), records('cards')
    revisions = {c['row_id']: c['published_revision'] for c in cards}
    if not captures or not cards or len(cards) != len(revisions):
        raise ValueError('Проверьте каталоги captures и cards и уникальность row_id')
    return captures, revisions


def archive(rows, final, errors):
    reasons = {e['ID строки']: e['Доказательство / причина'] for e in errors}
    cards = []
    for row in rows:
        key = row['ID строки']
        if not key.startswith('S019-1-'):
            continue
        label = final[key]
        lo, hi = bounds(label)
        cards.append(dict(id=key, site=row['Площадка'], pos=row['Позиция'],
                          service=label['service'], visit=label['condition'],
                          grade='yes' if lo else 'maybe' if hi else 'no',
                          evidence=reasons.get(key), parser=PARSING.get(key)))
    groups = {c['site'] for c in cards}
    if len(groups) != 3 or any(sorted(c['pos'] for c in cards if c['site'] == s) != list(range(1, 6))
                               for s in groups):
        raise ValueError('Для S019 нужны три полные пятёрки')
    return sorted(cards, key=lambda c: c['id'])


def attempts(captures, revisions, scenarios, starts):
    runs = [r for r in captures if r['run_id'].startswith('parser:') and 'S025' <= r['scenario'] <= 'S120']
    if not runs or len({r['run_id'] for r in runs}) != len(runs):
        raise ValueError('Нет данных S025–S120 или повторяется run_id')
    days = sorted({date.fromisoformat(r['collection_date']) for r in runs})
    if not starts:
        starts = [b for a, b in zip(days, days[1:]) if (b - a).days > 1]
    if starts != sorted(set(starts)) or any(d <= days[0] or d > days[-1] for d in starts):
        raise ValueError('Укажите по порядку даты начала второго и следующих сборов')
    groups = defaultdict(list)
    slices = defaultdict(set)
    for r in runs:
        n = 1 + bisect_right(starts, date.fromisoformat(r['collection_date']))
        slices[n].add(r['slice'])
        groups[n, r['scenario'], r['platform']].append(r)
    if set(slices) != set(range(1, len(starts) + 2)) or any(len(s) != 1 for s in slices.values()):
        raise ValueError('Проверьте даты начала сборов через --round-start')
    for (n, sid, site), group in sorted(groups.items()):
        group.sort(key=lambda r: (datetime.fromisoformat(r['collected_at']), r['run_id']))
        for i, run in enumerate(group, start=1):
            v = evaluate(run, scenarios, revisions)
            yield dict(round=n, day=run['collection_date'], scenario=sid, platform=site,
                       category=scenarios[sid]['Тип запроса'], attempt=i, is_first=int(i == 1),
                       is_last=int(i == len(group)), status=run['status'], filled=v['filled'],
                       unknown_slots=v['unknown'], graded=v['labelled'], matched=int(v['matched']),
                       saved=sum(bool(c['snapshot_id']) for c in run['results']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--snapshot', type=Path)
    source.add_argument('--api', action='store_true')
    parser.add_argument('--round-start', action='append', type=date.fromisoformat, default=[])
    parser.add_argument('--output', type=Path, default=Path('search-demo.html'))
    parser.add_argument('--csv', type=Path)
    parser.add_argument('--fragment', type=Path)
    args = parser.parse_args()
    rows, scenarios, _, final, errors = analyze(BOOK)
    captures, revisions = download() if args.api else snapshot(args.snapshot)
    data = list(attempts(captures, revisions, scenarios, args.round_start))
    if args.csv:
        with args.csv.open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)
    payload = dict(cards=archive(rows, final, errors), query=scenarios['S019']['Текст запроса'],
                   fields=list(data[0]), records=[list(row.values()) for row in data],
                   archive=sum(bool(c['snapshot_id']) for r in captures
                               if r['scenario'] <= 'S024' for c in r['results']))
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    fragment = (HERE / 'demo-panel.html').read_text(encoding='utf-8').replace('/*DATA*/', raw)
    if args.fragment:
        args.fragment.write_text(fragment, encoding='utf-8')
    shell = (HERE / 'demo-shell.html').read_text(encoding='utf-8')
    args.output.write_text(shell.replace('<!--PANEL-->', fragment), encoding='utf-8')
    print(f"{args.output} · сборов {data[-1]['round']} · попыток {len(data)}")


if __name__ == '__main__':
    main()
