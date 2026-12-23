#!/usr/bin/env python3
"""Экспорт расчётных данных сборщика в таблицы Markdown без запуска сайта."""
import argparse
import json
from pathlib import Path
import re


def cell(value):
    return str(value if value is not None else '—').replace('|', '\\|').replace('\n', ' ')


def pct(value):
    return '—' if value is None else f'{value * 100:.1f}%'


def interval(values):
    return pct(values[0]) if values[0] == values[1] else f'{pct(values[0])}–{pct(values[1])}'


def table(headers, rows):
    return ['| ' + ' | '.join(map(cell, headers)) + ' |',
            '| ' + ' | '.join('---' for _ in headers) + ' |',
            *['| ' + ' | '.join(map(cell, row)) + ' |' for row in rows]]


def render(data):
    totals = data['totals']
    out = [
        '# Качество поиска исполнителей в Санкт-Петербурге', '',
        f"По плану — {totals['total']} выдач. Карточек со ссылками — {totals['sourceRows']}, с итоговой оценкой — {totals['finalized']}. "
        f"Записей в журнале — {totals['observed']}. Подтверждённых органических топ‑5 — "
        f"{totals['confirmed']}, из них с рассчитанными метриками — {totals['n']}.", '',
        '## Покрытие журнала', '',
        'Доступными считаются успешные и пустые выдачи. Короткие и пустые учитываются только '
        'при подтверждённом составе. Прочерк означает, что для показателя недостаточно данных.', '',
    ]
    coverage = []
    quality = []
    for row in data['byType']:
        if row['type'] is None:
            counts = [row['available'], row['short'], row['empty'], row['loadErrors'],
                      row['parseErrors'], row['unknownStatus'], row['unknownSlots']]
            coverage.append([row['slice'], row['platform'], row['total'], row['observed'],
                             *(counts if row['observed'] else ['—'] * len(counts))])
        if row['observed']:
            quality.append([
                row['slice'], row['platform'], row['type'] or 'Все типы',
                row['confirmed'], row['n'], row['pendingLabels'] if row['confirmed'] else '—',
                row['unknownLabels'] if row['confirmed'] else '—',
                interval(row['precision']), interval(row['success']),
            ])
    out += table(['Срез', 'Площадка', 'План', 'Записано', 'Доступно', 'Короткие', 'Пустые',
                  'Ошибка загрузки', 'Ошибка разбора', 'Статус неизвестен', 'Мест unknown'], coverage)
    out += ['', '## Качество по площадкам и типам запросов', '',
            'В таблице представлены группы с записями журнала. Каждая оценённая выдача имеет '
            'одинаковый вес. Для точности@5 число точных совпадений делится на пять, включая пустые места. Для доли сценариев '
            'с ответом достаточно одного точного совпадения. Верхняя граница учитывает оценки '
            'unknown, если точное совпадение ещё возможно. Неизвестная позиция исключает выдачу '
            'из расчёта целиком.', '']
    if quality:
        out += table(['Срез', 'Площадка', 'Тип', 'Подтверждён топ‑5', 'Оценено выдач',
                      'Карточек без оценки', 'Оценок unknown', 'Точность@5', 'С точным ответом'], quality)
    if not totals['n']:
        out += ['', 'Нет выдач, для которых одновременно подтверждены органические позиции, '
                'заполнены оценки всех занятых мест и отсутствуют известные расхождения с запросом.']
    out += ['', '## Сравнение площадок', '', 'Общие доступные — пары без известных расхождений в условиях. Пропуски в запросе, городе или фильтрах ограничивают сопоставимость. Метрики рассчитаны только по парам с оценками на обеих сторонах.', '']
    out += table(['Срез','Площадка 1','Площадка 2','Общие доступные','Общие оценённые','Точность 1','Точность 2','Ответ 1','Ответ 2'],
        [[r['slice'],*r['names'],r['available'],r['left']['n'],interval(r['left']['precision']),interval(r['right']['precision']),interval(r['left']['success']),interval(r['right']['success'])] for r in data['platformsCompared']])
    out += ['', '## Сравнение срезов', '', 'В сравнении учитываются пары с интервалом 7–10 календарных дней и совпадающими условиями. В журнале для обеих выдач нужны фактический запрос, город и фильтры.', '']
    out += table(['Площадка','Общие доступные','Исключено','Общие оценённые','Точность первый','Точность повторный','Ответ первый','Ответ повторный','Жаккар','Пар с ID'],
        [[r['platform'],r['available'],r['excluded'],r['left']['n'],interval(r['left']['precision']),interval(r['right']['precision']),interval(r['left']['success']),interval(r['right']['success']),r['overlap']['value'],r['overlap']['n']] for r in data['slicesCompared']])
    if data['evidence']:
        evidence = data['evidence']
        out += ['', '## Архив', '',
                f"В {evidence['archives']} партиях найдено {evidence['cards']} уникальных карточек "
                f"по плану и {evidence['snapshots']} сочетаний сценария, площадки и среза со снимком. "
                f"Повторных записей — {evidence['repeated']}, ID вне плана — {evidence['outsidePlan']}. "
                "Один ID может встречаться в разные даты.", '']
        out += table(['Дата', 'Площадка', 'Карточки', 'Снимки', 'Сценарии'],
                     [[r['date'], r['platform'], r['cards'], r['snapshots'], r['scenarios']]
                      for r in evidence['daily']])
    out += ['', '## Массовая обработка']
    if data['mass']:
        out += [''] + table(['Дата','Площадка','Попыток','Доступно','Средняя длина','Короткие','Пустые','Ошибка загрузки','Ошибка разбора','Доля повторов'],[[r['date'],r['platform'],r['total'],r['available'],r['meanLength'],r['short'],r['empty'],r['loadErrors'],r['parseErrors'],pct(r['repeatRate'])] for r in data['mass']])
    elif not (data.get('handler') or {}).get('daily'):
        out += ['', 'Нормализованный архив наблюдений для расчёта не передан.']
    handler = data.get('handler') or {}
    if handler.get('daily') or handler.get('changes'):
        out += ['', '### Данные обработчика участника 5', '', cell(handler['source']), '']
        out += table(['Дата', 'Площадка', 'Попыток', 'Доступность', 'Средняя длина', 'Пустых', 'Ошибки загрузки', 'Ошибки разбора', 'Повторных позиций'],
            [[r['day'], r['platform'], r['attempts'], pct(float(r['availability'])) if r['availability'] else '—', r['mean_length'] or '—', r['empty'], r['load_errors'], r['parse_errors'], r['duplicate_positions']] for r in handler.get('daily', [])])
        out += ['', '### Изменения состава по сценариям', '',
                'Коэффициент Жаккара равен числу общих исполнителей, делённому на число '
                'уникальных исполнителей в двух выдачах вместе.', '']
        out += table(['Дата', 'Предыдущая дата', 'Площадка', 'Сценарий', 'Пересечение', 'Объединение', 'Жаккар'],
            [[r['day'], r['previous_day'], r['platform'], r['scenario'], r['common'], r['total'], r['jaccard'] or '—'] for r in handler.get('changes', [])])
    out += ['', '## Замеры', '']
    if data['benchmarks']:
        out += table(['Операция','Время, с','Пиковая память, МиБ','Источник'],[[r['scope'],r['seconds'],r['peak_mib'],r['source']] for r in data['benchmarks']])
    else: out += ['Для сравнения времени и пиковой памяти нужны замеры на одной дате, полном архиве и при добавлении раунда.']
    if data['pilot']:
        out += ['', '## Ручной пилот', '', 'Первый просмотр пяти видимых карточек без явной пометки рекламы. Органический порядок отдельно не подтверждён; данные нельзя обобщать на площадку.', '']
        for r in data['pilot']:
            out += [f"### {r['scenario']}: {r['query']}", '', f"{r['platform']}, {r['slice']} срез. Доля точных среди пяти видимых карточек: {interval(r['precision'])}.", '']
            out += table(['Позиция','Оценка услуги','Условие','Основание'],[[i,s['service'],s['condition'] or 'Не задано',s['evidence']] for i,s in enumerate(r['slots'],1)])
            out += ['']
        out += ['Оценка услуги: 2 — точная, 1 — частичная, 0 — другая.']
    out += ['', '## Проблемный сценарий', '']
    example = next((r for r in data['mismatches'] if r['scenario'] == 'S019' and 'на дому' in r['planned'] and 'на дому' not in r['observed']), None)
    if example:
        out += [f"В {example['count']} сохранённых ссылках Профи.ру для S019 параметр searchTerm не содержит «на дому». Влияние этого расхождения на качество выдачи пока неизвестно. При проверке нового ранжирования важно сохранить условие выезда в запросе и сверить его с конкретной услугой.", '']
    else:
        out += ['Подтверждённый пример расхождения S019 в загруженной таблице отсутствует.', '']
    out += ['## Источники и ограничения', '', 'Оценки взяты из итоговых полей книги, а состав органической выдачи определяется по журналу. Для сравнения нужны общие сценарии с сопоставимыми условиями сбора.', '']
    if not data['totals']['observed']:
        out += ['В текущем расчёте нет записей нормализованного журнала.', '']
    return '\n'.join(out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path,help='JSON или HTML, сгенерированный dashboard/build.ts')
    parser.add_argument('output',type=Path,help='путь к отчёту Markdown')
    parser.add_argument('--overview', type=Path, help='обзор API перед результатами по книге')
    parser.add_argument('--appendix', action='append', type=Path, default=[],
                        help='добавить готовый раздел Markdown; можно указать несколько раз')
    args=parser.parse_args()
    source=args.input.read_text(encoding='utf-8')
    if source.lstrip().startswith('{'):
        data=json.loads(source)
    else:
        match=re.search(r'^const data = (.*);$',source,re.M)
        if not match: parser.error('в файле нет расчётных данных сборщика')
        data=json.loads(match.group(1))
    report = render(data)
    if args.overview:
        title, body = report.split('\n', 1)
        overview = args.overview.read_text(encoding='utf-8').strip()
        report = f'{title}\n\n{overview}\n\n## План S001–S024 и журнал S001 из ZIP\n{body}'
    if args.appendix:
        sections = [report.rstrip()]
        sections.extend(path.read_text(encoding='utf-8').strip() for path in args.appendix)
        report = '\n\n---\n\n'.join(sections) + '\n'
    args.output.write_text(report, encoding='utf-8')


if __name__ == '__main__':
    main()
