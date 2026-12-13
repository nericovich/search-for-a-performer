"""Сводка по опубликованным карточкам и органическим позициям API команды."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import quote

from agreed_report import analyze
from part4_report import bounds, interval, table
from review_audit import clean

ROOT = Path(__file__).resolve().parents[1]
BOOK = ROOT / 'outputs/Качество_поиска_—_согласованная_разметка.xlsx'


def api_reader():
    token = os.environ.pop('API_TOKEN', None) or getpass.getpass('Токен чтения API: ')
    if not token or any(char.isspace() for char in token):
        raise ValueError('Проверьте токен API')

    def request(endpoint, raw=False):
        result = subprocess.run(
            ['curl', '-q', '-fsS', '--max-time', '35', '--retry', '2', '-H', '@-',
             'https://kazeev.ru/search-api/v1/' + endpoint],
            input=f'Authorization: Bearer {token}\n'.encode(), stdout=subprocess.PIPE, check=True,
        )
        return result.stdout if raw else json.loads(result.stdout)

    return request


def download(request=None):
    if request is None:
        request = api_reader()

    def identifiers(resource, field):
        ids = []
        while True:
            page = request(f'{resource}?limit=500&offset={len(ids)}')
            ids.extend(row[field] for row in page)
            if len(page) < 500:
                break
        if not all(ids) or len(set(ids)) != len(ids):
            raise ValueError(f'{resource}: отсутствует или повторяется ID')
        return ids

    runs = identifiers('captures', 'run_id')
    cards = identifiers('cards', 'row_id')
    with ThreadPoolExecutor(max_workers=4) as pool:
        captures = list(pool.map(request, ('captures/' + quote(key, safe='') for key in runs)))
        details = pool.map(request, ('cards/' + quote(key, safe='') for key in cards))
        revisions = {card['row_id']: card['published_revision'] for card in details}
    if [row['run_id'] for row in captures] != runs or set(revisions) != set(cards):
        raise ValueError('Полученные ID расходятся со списком API')
    if runs != identifiers('captures', 'run_id') or cards != identifiers('cards', 'row_id'):
        raise ValueError('Состав API изменился во время выгрузки. Повторите расчёт.')
    return captures, revisions


def evaluate(run, scenarios, revisions):
    scenario = scenarios[run['scenario']]
    slots = sorted(run['organic_top5'], key=lambda item: item['position'])
    if [item['position'] for item in slots] != [1, 2, 3, 4, 5]:
        raise ValueError(f"{run['run_id']}: неверная нумерация")
    if run['status'] == 'empty' and any(item['state'] != 'empty' for item in slots):
        raise ValueError(f"{run['run_id']}: противоречивая пустая выдача")
    results = {r['row_id']: r for r in run['results']}
    scores = []
    filled = unknown = 0
    positions = []
    for slot in slots:
        if slot['state'] == 'unknown':
            unknown += 1
            continue
        if slot['state'] == 'empty':
            continue
        key = slot['row_id']
        card = results.get(key)
        if (slot['state'] != 'filled' or not card or card['is_ad'] is not False
                or card['position'] != slot['result_position'] or key not in revisions):
            raise ValueError(f"{run['run_id']}: позиция расходится с показом")
        positions.append(card['position'])
        filled += 1
        data = (revisions[key] or {}).get('data', {})
        condition = data.get('condition_grade')
        label = {
            'service': clean(data.get('service_grade')),
            'condition': {'yes': 'да', 'no': 'нет', 'unknown': 'unknown', None: ''}[condition],
            'context': (run['platform'], run['entered_query'], clean(scenario['Условие']), run['slice']),
        }
        score = bounds(label)
        if score is not None:
            scores.append(score)
    if None in positions or positions != sorted(set(positions)):
        raise ValueError(f"{run['run_id']}: нарушен порядок органических позиций")
    available = run['status'] in {'ok', 'empty'}
    confirmed = available and not unknown
    matched = clean(run['entered_query']) == clean(scenario['Текст запроса'])
    totals = None
    if confirmed and matched and len(scores) == filled:
        totals = [sum(score[i] for score in scores) for i in (0, 1)]
    return dict(available=available, confirmed=confirmed, filled=filled, unknown=unknown,
                labelled=len(scores), totals=totals, matched=matched)


def card_inventory(captures, revisions, plan, runs, primary):
    saved = {}
    for run in captures:
        for result in run['results']:
            if not result['snapshot_id']:
                continue
            key = result['row_id']
            if key not in revisions or key in saved:
                raise ValueError(f'{key}: ID карточки отсутствует или повторяется')
            saved[key] = run['run_id']

    archived = sum(not run_id.startswith('parser:') for run_id in saved.values())
    missing = revisions.keys() - saved.keys()
    gaps = sorted({(plan[key]['ID сценария'], plan[key]['Площадка'], plan[key]['Срез'])
                   for key in missing if key in plan})
    lines = [
        f'Из {len(revisions)} строк API у {len(saved)} есть сохранённые карточки. '
        f'В архиве их {archived}, в новых сборах — {len(saved) - archived}. '
        f'Строк без карточки — {len(missing)}.',
    ]
    if gaps:
        lines.append('Пропуски в архиве — ' + ', '.join(
            f'{scenario} ({platform}, {period.lower()} срез)' for scenario, platform, period in gaps
        ) + '.')

    selected = {run['run_id'] for run in primary}
    extras = defaultdict(int)
    for run in runs:
        if run['run_id'] not in selected:
            count = sum(bool(result['snapshot_id']) for result in run['results'])
            if count:
                extras[run['scenario'], run['platform']] += count
    if extras:
        details = ', '.join(f'{n} по {scenario} ({platform})'
                            for (scenario, platform), n in sorted(extras.items()))
        lines.append(f'В итоговую выборку S025–S120 не вошли карточки из других попыток '
                     f'({sum(extras.values())} всего) — {details}.')
    return '\n\n'.join(lines)


def render(captures, revisions):
    rows, scenarios, _, _, _ = analyze(BOOK)
    plan = {row['ID строки']: row for row in rows}
    history = [r for r in captures if r['scenario'] <= 'S024']
    runs = [r for r in captures if 'S025' <= r['scenario'] <= 'S120' and r['slice'] == 'Первый']
    groups = defaultdict(list)
    for run in runs:
        groups[run['platform'], run['scenario']].append(run)
    primary = []
    for key, attempts in groups.items():
        selected = [r for r in attempts if r['selected']]
        if not selected:
            raise ValueError(f'{key}: API не выбрал попытку')
        primary.append(max(selected, key=lambda r: (datetime.fromisoformat(
            r['collected_at'].replace('Z', '+00:00')), r['run_id'])))
    metrics = {r['run_id']: evaluate(r, scenarios, revisions) for r in runs}
    platforms = sorted({r['platform'] for r in runs})
    attempts_table = []
    quality_table = []
    for platform in platforms:
        attempts = [r for r in runs if r['platform'] == platform]
        chosen = [metrics[r['run_id']] for r in primary if r['platform'] == platform]
        attempts_table.append([
            platform, len(attempts), sum(r['status'] == 'ok' for r in attempts),
            sum(r['status'] == 'empty' for r in attempts),
            sum(r['status'] in ('load_error', 'parse_error') for r in attempts),
            len(attempts) - len(chosen),
        ])
        scored = [row['totals'] for row in chosen if row['totals'] is not None]
        precision = success = '—'
        if scored:
            precision = interval([sum(s[i] for s in scored) / (5 * len(scored)) for i in (0, 1)])
            success = interval([sum(s[i] > 0 for s in scored) / len(scored) for i in (0, 1)])
        quality_table.append([
            platform, len(chosen), sum(r['available'] for r in chosen),
            sum(r['confirmed'] and r['filled'] == 5 for r in chosen),
            sum(r['confirmed'] and 0 < r['filled'] < 5 for r in chosen),
            sum(r['confirmed'] and not r['filled'] for r in chosen),
            sum(r['unknown'] for r in chosen), sum(r['labelled'] for r in chosen),
            len(scored), precision, success,
        ])
    dates = sorted({r['collection_date'] for r in runs})
    if not dates:
        raise ValueError('В API нет запусков S025–S120 первого среза')
    published = sum(revision is not None for revision in revisions.values())
    unknown_history = sum(r['status'] == 'unknown' for r in history)
    selected_cards = sum(metrics[r['run_id']]['filled'] for r in primary)
    screenshots = sum(any(m['kind'] == 'serp_screenshot' and m['status'] == 'ready'
                          for m in r['media']) for r in primary)
    mismatches = sum(not metrics[r['run_id']]['matched'] for r in primary)
    return '\n\n'.join([
        '## Карточки в API команды',
        card_inventory(captures, revisions, plan, runs, primary),
        f'Строк с опубликованной версией — {published}. Для расчёта качества нужна оценка услуги. '
        'Если запрос содержит условие, нужна также оценка его выполнения.',
        '## Первый срез S025–S120',
        f"Даты первого среза по Москве — {', '.join(dates)}. Всего запусков в базе — {len(captures)}. "
        f"Для S001–S024 статус неизвестен у {unknown_history} из {len(history)} архивных запусков. "
        'Отдельный журнал S001 из ZIP разобран ниже.',
        f"По S025–S120 получено {len(runs)} попыток для {len(groups)} сочетаний сценария и площадки. "
        'Повторные попытки учитываются в этой таблице независимо от исхода.',
        table(['Площадка', 'Попыток', 'Успешные', 'Пустые', 'Ошибки', 'Дополнительные попытки'], attempts_table),
        '### Первые пять позиций по журналу API',
        'Проверка команды от 13 декабря 2026 года выявила пометку «Продвинуто» у 478 из 490 позиций '
        'Авито в 96 из 98 успешных попыток. Для этих позиций журнал указывал `is_ad=false`. '
        'Эта таблица описывает исходный журнал до сверки HTML. Органический порядок рассчитан отдельно.',
        'Для каждого сценария на каждой площадке взят самый поздний запуск с `selected=true`. '
        'Каждая занятая позиция сверена с порядком, ID и признаком `is_ad=false` в показах. '
        f'Занятых мест — {selected_cards}. Выдач с готовым снимком — {screenshots}. '
        f'Расхождений запроса с планом — {mismatches}. Точное совпадение определяется по опубликованным '
        'оценкам услуги и ограничения. При отсутствии оценок точность и доля ответов обозначены прочерками.',
        table(['Площадка', 'Выдач', 'Доступно', 'Полные', 'Короткие', 'Пустые', 'Мест unknown',
               'Оценено карточек', 'Оценено выдач', 'Точность@5', 'С ответом'], quality_table),
        'Повторные попытки в пределах первого среза учитываются только один раз в таблице по выбранным выдачам. '
        'Для сравнения качества по датам требуется повторный срез с интервалом 7–10 дней.',
    ]) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_text(render(*download()), encoding='utf-8')
