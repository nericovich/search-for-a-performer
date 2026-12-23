"""Recheck December's first collection against the original HTML, without writing to the API."""
import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from api_report import BOOK, analyze, api_reader, download, evaluate
from demo import snapshot

YANDEX, PROFI, AVITO = 'Яндекс Исполнители', 'Профи.ру', 'Авито Услуги'


def document(request, record):
    docs = [d for d in record['documents'] if d['kind'] == 'html']
    if len(docs) != 1:
        raise ValueError('Ожидался один исходный HTML')
    doc = docs[0]
    body = request('documents/' + quote(doc['id'], safe=''), raw=True)
    if hashlib.sha256(body).hexdigest() != doc['sha256']:
        raise ValueError('Контрольная сумма HTML не совпала')
    from lxml import html
    return html.fromstring(body.decode('utf-8')), doc['sha256']


def avito_page(root, run, digest):
    items = {}
    for item in root.xpath('//*[@data-marker="item"]'):
        links = (item.xpath('.//a[@data-marker="item-title"]/@href') or
                 item.xpath('.//a[contains(@href,"/sankt-peterburg/predlozheniya_uslug/")]/@href'))
        if not links:
            continue
        texts = {s.strip().casefold() for s in item.xpath(
            './/text()[not(ancestor::script) and not(ancestor::style)]')}
        label = 'Продвинуто' if 'продвинуто' in texts else 'Реклама' if 'реклама' in texts else None
        items.setdefault(urlparse(links[0]).path, label)
    paths = [urlparse(c['url']).path for c in run['results']]
    if paths != list(items)[:5]:
        raise ValueError('Порядок первых пяти объявлений не совпал с HTML')
    return dict(sha256=digest, labels=[items[p] for p in paths], positions=[1, 2, 3, 4, 5])


def profi_page(root, url):
    pid = parse_qs(urlparse(url).query)['profileId'][0]
    target = f'/profile/{pid}/reviews'.casefold()
    roots = root.xpath('//*[contains(@class,"Profile_common_container")]')
    matches = [r for r in roots if any(
        unquote(urlparse(link).path).casefold().rstrip('/') == target
        for link in r.xpath('.//a/@href'))]

    def present(path):
        fields = matches[0].xpath(path) if len(matches) == 1 else []
        return len(fields) == 1 and bool(fields[0].text_content().strip())

    title = './/*[@data-testid="profileAboutTitle"]'
    return dict(matched=len(matches), name=present('.//*[@data-testid="profile_prep_name"]'),
                about=present(title), description=present(
                    title + '/following-sibling::*[1][contains(@class,"markdown")]'))


def check_run(run, request=None, cache=None):
    if run['status'] != 'ok':
        return None, []

    def cached(folder, key):
        return json.loads((cache / folder / (quote(key, safe='') + '.json')).read_text(encoding='utf-8'))

    if run['platform'] == AVITO:
        if cache:
            return cached('avito', run['run_id']), []
        root, digest = document(request, run)
        return avito_page(root, run, digest), []
    profiles = []
    if run['platform'] == PROFI:
        for card in run['results']:
            if cache:
                profiles.append(cached('profi', card['row_id']))
            else:
                source = request('cards/' + quote(card['row_id'], safe=''))
                if source['url'] != card['url'] or source['row_id'] != card['row_id']:
                    raise ValueError('Карточка не соответствует показу')
                root, _ = document(request, source)
                profiles.append(profi_page(root, card['url']))
    return None, profiles


def correct(run, audit):
    if not audit:
        return run
    row = deepcopy(run)
    order = [1, 2, 3, 4, 5]
    if (audit['positions'] != order or [c['position'] for c in row['results']] != order
            or len(audit['labels']) != 5 or [s['position'] for s in row['organic_top5']] != order
            or audit['sha256'] not in [d['sha256'] for d in row['documents'] if d['kind'] == 'html']):
        raise ValueError('Проверьте снимок и порядок выдачи Авито')
    for index, (card, label) in enumerate(zip(row['results'], audit['labels'])):
        if label == 'Продвинуто':
            card.update(is_ad=None, ad_label=label)
        elif label is not None:
            raise ValueError('Требуется отдельная проверка рекламной метки')
        if card['is_ad'] is not False:
            for slot in row['organic_top5'][index:]:
                slot.update(state='unknown', row_id=None, result_position=None)
    return row


def providers(run):
    result = []
    for card in run['results']:
        url = urlparse(card['url'])
        if run['platform'] == YANDEX:
            result.append(re.fullmatch(r'/profile/[^/]+-(\d+)/?', url.path)[1])
        elif run['platform'] == PROFI:
            result.append(parse_qs(url.query)['profileId'][0])
    return result


def calculate(captures, revisions, request=None, cache=None):
    scenarios = analyze(BOOK)[1]
    runs = [r for r in captures if 'S025' <= r['scenario'] <= 'S120' and r['slice'] == 'Первый']
    if not runs or len({r['run_id'] for r in runs}) != len(runs):
        raise ValueError('Нет данных первого среза или повторяется run_id')
    groups = defaultdict(list)
    profiles = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks = pool.map(lambda r: check_run(r, request, cache), runs)
        for run, (audit, cards) in zip(runs, checks):
            profiles.extend(cards)
            groups[run['platform'], run['scenario']].append((correct(run, audit), audit))
    table = []
    stats = dict(profi=dict(cards=len(profiles), names=sum(c['name'] for c in profiles),
                            descriptions=sum(c['description'] for c in profiles),
                            missing_about=sum(c['matched'] == 1 and not c['about'] for c in profiles),
                            unresolved=sum(c['matched'] != 1 for c in profiles)),
                 providers={}, retries={})
    ids = defaultdict(list)
    for (site, sid), group in sorted(groups.items()):
        group.sort(key=lambda t: (datetime.fromisoformat(t[0]['collected_at'].replace('Z', '+00:00')),
                                  t[0]['run_id']))
        for idx, (run, audit) in enumerate(group):
            v = evaluate(run, scenarios, revisions)
            table.append(dict(scenario=sid, platform=site, day=run['collection_date'],
                              attempt=idx+1, first=int(idx == 0), last=int(idx == len(group)-1),
                              status=run['status'], visible=len(run['results']),
                              promoted=audit['labels'].count('Продвинуто') if audit else None,
                              filled=v['filled'], unknown=v['unknown'], graded=v['labelled'],
                              matched=int(v['matched'])))
        first, last = group[0][0], group[-1][0]
        if site in (YANDEX, PROFI) and last['status'] == 'ok':
            ids[site].append(providers(last))
            if len(group) > 1 and first['status'] == 'ok':
                a, b = set(providers(first)), set(providers(last))
                stats['retries'][site + ' ' + sid] = dict(common=len(a & b), total=len(a | b),
                                                          jaccard=len(a & b)/len(a | b) if a or b else None)
    for site, groups in ids.items():
        stats['providers'][site] = dict(unique=len({i for g in groups for i in g}),
                                        repeated=sum(len(g) - len(set(g)) for g in groups))
    return table, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--snapshot', type=Path)
    source.add_argument('--api', action='store_true')
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    request = api_reader() if args.api else None
    data = download(request) if args.api else snapshot(args.snapshot)
    rows, stats = calculate(*data, request=request, cache=args.snapshot)
    args.directory.mkdir(parents=True, exist_ok=True)
    with (args.directory / 'search-positions-2026-12-13.csv').open(
            'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    (args.directory / 'search-audit.json').write_text(
        json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
