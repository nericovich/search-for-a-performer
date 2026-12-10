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
    out = ['# Результаты качества поиска', '',
           'Метрики качества рассчитываются по подтверждённым органическим позициям и итоговой разметке. «Записано» — число наблюдений в переданном журнале; при отсутствии журнала это 0, даже если в архиве есть карточки и снимки. Прочерк означает отсутствие данных, не нулевое значение.', '',
           '## Качество по площадкам и типам запросов', '']
    rows = []
    for r in data['byType']:
        rows.append([r['slice'], r['platform'], r['type'] or 'Все типы', r['total'], r['observed'], r['available'] if r['observed'] else '—', r['n'],
                     interval(r['precision']), interval(r['success']), r['unknownLabels'] if r['observed'] else '—',
                     f"{r['short']} / {r['empty']}" if r['observed'] else '—',
                     f"{r['loadErrors']} / {r['parseErrors']}" if r['observed'] else '—'])
    out += table(['Срез','Площадка','Тип','План','Записано','Доступно','Оценено','Точность топ-5','С точным ответом','Unknown','Короткие / пустые','Ошибки загрузки / разбора'],rows)
    out += ['', '## Сравнение площадок', '', 'Общие доступные — пары без известных расхождений в условиях; если сведения о запросе, городе или фильтрах отсутствуют, совпадение условий не подтверждено. Метрики рассчитаны только по парам с оценками на обеих сторонах.', '']
    out += table(['Срез','Площадка 1','Площадка 2','Общие доступные','Общие оценённые','Точность 1','Точность 2','Ответ 1','Ответ 2'],
        [[r['slice'],*r['names'],r['available'],r['left']['n'],interval(r['left']['precision']),interval(r['right']['precision']),interval(r['left']['success']),interval(r['right']['success'])] for r in data['platformsCompared']])
    out += ['', '## Сравнение срезов', '', 'В сравнении учитываются пары с интервалом 7–10 календарных дней. Пары без обеих дат исключаются.', '']
    out += table(['Площадка','Общие доступные','Исключено','Общие оценённые','Точность первый','Точность повторный','Ответ первый','Ответ повторный','Жаккар','Пар с ID'],
        [[r['platform'],r['available'],r['excluded'],r['left']['n'],interval(r['left']['precision']),interval(r['right']['precision']),interval(r['left']['success']),interval(r['right']['success']),r['overlap']['value'],r['overlap']['n']] for r in data['slicesCompared']])
    out += ['', '## Архив', '', 'Сохранённые файлы не подтверждают органический порядок или релевантность. Снимки считаются по сочетаниям сценария, площадки и среза; по датам — по таким сочетаниям на каждую дату. Один и тот же ID, встречающийся в разные даты, может входить в несколько строк таблицы.', '']
    if data['evidence']:
        e=data['evidence'];out += [f"Архивов: {e['archives']}; уникальных карточек по плану: {e['cards']}; сочетаний со снимком: {e['snapshots']}; повторных записей: {e['repeated']}; ID вне плана: {e['outsidePlan']}.", '']
        out += table(['Дата','Площадка','Карточки','Снимки','Сценарии'],[[r['date'],r['platform'],r['cards'],r['snapshots'],r['scenarios']] for r in e['daily']])
    else: out += ['Архив не загружен.']
    out += ['', '## Массовая обработка', '']
    if data['mass']:
        out += table(['Дата','Площадка','Попыток','Доступно','Средняя длина','Короткие','Пустые','Ошибка загрузки','Ошибка разбора','Доля повторов'],[[r['date'],r['platform'],r['total'],r['available'],r['meanLength'],r['short'],r['empty'],r['loadErrors'],r['parseErrors'],pct(r['repeatRate'])] for r in data['mass']])
    elif not (data.get('handler') or {}).get('daily'):
        out += ['Нормализованный архив наблюдений для расчёта не передан.']
    handler = data.get('handler') or {}
    if handler.get('daily') or handler.get('changes'):
        out += ['', '### Данные обработчика участника 5', '', 'Источник: ' + cell(handler['source']), '']
        out += table(['Дата', 'Площадка', 'Попыток', 'Доступность', 'Средняя длина', 'Пустых', 'Ошибки загрузки', 'Ошибки разбора', 'Повторных позиций'],
            [[r['day'], r['platform'], r['attempts'], pct(float(r['availability'])) if r['availability'] else '—', r['mean_length'] or '—', r['empty'], r['load_errors'], r['parse_errors'], r['duplicate_positions']] for r in handler.get('daily', [])])
        out += ['', '### Изменения состава по сценариям', '']
        out += table(['Дата', 'Предыдущая дата', 'Площадка', 'Сценарий', 'Пересечение', 'Объединение', 'Жаккар'],
            [[r['day'], r['previous_day'], r['platform'], r['scenario'], r['common'], r['total'], r['jaccard'] or '—'] for r in handler.get('changes', [])])
    out += ['', '## Замеры', '']
    if data['benchmarks']:
        out += table(['Операция','Время, с','Пиковая память, МиБ','Источник'],[[r['scope'],r['seconds'],r['peak_mib'],r['source']] for r in data['benchmarks']])
    else: out += ['Замеры на реальных данных не переданы.']
    out += ['', '## Ручной пилот', '', 'Первый просмотр пяти видимых карточек без явной пометки рекламы. Органический порядок отдельно не подтверждён; данные нельзя обобщать на площадку.', '']
    for r in data['pilot']:
        out += [f"### {r['scenario']}: {r['query']}", '', f"{r['platform']}, {r['slice']} срез. Доля точных среди пяти видимых карточек: {interval(r['precision'])}.", '']
        out += table(['Позиция','Оценка услуги','Условие','Основание'],[[i,s['service'],s['condition'] or 'Не задано',s['evidence']] for i,s in enumerate(r['slots'],1)])
        out += ['']
    out += ['Оценка услуги: 2 — точная, 1 — частичная, 0 — другая. Для S019 выезд принят по общим сведениям профиля; связь выезда именно с заменой насоса не проверена для всех.', '',
            '## Проблемный сценарий', '']
    example = next((r for r in data['mismatches'] if r['scenario'] == 'S019' and 'на дому' in r['planned'] and 'на дому' not in r['observed']), None)
    if example:
        out += [f"В {example['count']} сохранённых ссылках Профи.ру для S019 параметр searchTerm не содержит «на дому». Это расхождение параметра, а не доказательство влияния на релевантность. Предлагается проверять фильтр подтверждённого выезда в контролируемом сравнении, включая долю пустых выдач.", '']
    else:
        out += ['Подтверждённый пример расхождения S019 в загруженной таблице отсутствует.', '']
    out += ['## Источники и ограничения', '', 'Источники зависят от файлов, переданных сборщику: таблица команды, архив и нормализованный журнал. Для итоговых результатов нужны проверенные оценки, подтверждённый органический порядок и сопоставимость условий сбора.', '']
    if not data['totals']['observed']:
        out += ['В текущем расчёте нет записей нормализованного журнала.', '']
    return '\n'.join(out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path,help='JSON или HTML, сгенерированный dashboard/build.ts')
    parser.add_argument('output',type=Path,help='путь к отчёту Markdown')
    args=parser.parse_args()
    source=args.input.read_text(encoding='utf-8')
    if source.lstrip().startswith('{'):
        data=json.loads(source)
    else:
        match=re.search(r'^const data = (.*);$',source,re.M)
        if not match: parser.error('в файле нет расчётных данных сборщика')
        data=json.loads(match.group(1))
    args.output.write_text(render(data),encoding='utf-8')


if __name__ == '__main__':
    main()
