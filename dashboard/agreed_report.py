#!/usr/bin/env python3
"""Отчёт по итоговым полям книги; порядок выдачи из XLSX не выводится."""
import argparse
import hashlib
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
import openpyxl
from part4_report import bounds, complete_metrics, interval, table
from review_audit import clean


def records(sheet, key):
    rows=iter(sheet.values)
    for row in rows:
        if key in row:
            headers={v:i for i,v in enumerate(row) if v is not None}
            break
    else: raise ValueError(f'Нет заголовка {key}')
    for row in rows:
        item={h:row[i] if i<len(row) else None for h,i in headers.items()}
        if item.get(key): yield item


def analyze(path):
    book=openpyxl.load_workbook(path,data_only=True,read_only=True)
    try:
        scenarios={r['ID']:r for r in records(book['Сценарии'],'ID')}
        rows=list(records(book['Разметка'],'ID строки'))
        if len({r['ID строки'] for r in rows}) != len(rows): raise ValueError('Повтор ID строки')
        labels={}
        for r in rows:
            sc=scenarios[r['ID сценария']]
            service,condition=clean(r['Услуга итог']),clean(r['Условие итог'])
            if service not in ('','0','1','2','unknown') or condition not in ('','да','нет','unknown'):
                raise ValueError(f"Неверная итоговая оценка {r['ID строки']}")
            labels[r['ID строки']]={'service':service,'condition':condition,'context':(r['Площадка'],sc['Текст запроса'],clean(sc['Условие']),r['Срез'])}
        finalized={rid:r for rid,r in labels.items() if bounds(r) is not None}
        errors=[r for r in records(book['Разбор ошибок'],'ID строки') if r['ID строки'] in labels]
        for r in errors:
            label=labels[r['ID строки']]
            if clean(r['Услуга итог'])!=label['service'] or clean(r['Условие итог'])!=label['condition']:
                raise ValueError(f"Разбор расходится с итогом: {r['ID строки']}")
        return rows,scenarios,labels,finalized,errors
    finally: book.close()


def paired_dates(rows):
    dates = defaultdict(set)
    for row in rows:
        day = row['Дата сбора']
        if row['URL карточки'] and day:
            if isinstance(day, datetime):
                day = day.date()
            elif isinstance(day, str):
                day = date.fromisoformat(day)
            dates[row['ID сценария'], row['Площадка'], row['Срез']].add(day)
    for (scenario, platform, slice_name), repeat in sorted(dates.items()):
        if slice_name != 'Повторный':
            continue
        first = dates.get((scenario, platform, 'Первый'), set())
        if len(first) == len(repeat) == 1:
            start, end = next(iter(first)), next(iter(repeat))
            yield scenario, platform, start, end, (end - start).days


def render(path):
    rows,scenarios,labels,final,errors=analyze(path)
    metrics=complete_metrics(final)
    pairs = list(paired_dates(rows))
    interval_counts = Counter(days for *_, days in pairs)
    coverage=defaultdict(list)
    for r in rows: coverage[(r['Срез'],r['Площадка'],scenarios[r['ID сценария']]['Тип запроса'])].append(r)
    out=['# Часть 4. Итоговые оценки сохранённых карточек',
         f'Источник: {path.name}. Расчёт по колонкам «Услуга итог» и «Условие итог». Проверены допустимые оценки, уникальность ID и совпадение решений листа «Разбор ошибок» с итоговыми полями.',
         f"В плане {len(rows)} позиций, URL заполнены у {sum(bool(r['URL карточки']) for r in rows)}. Итоговая оценка полна у {len(final)} карточек; решений разбора — {len(errors)}. Пустая итоговая ячейка не равна unknown.",
         '## Результаты по полным пятёркам',
         'Это доля точных ответов среди пяти сохранённых позиций, а не подтверждённая точность органического топ-5: нормализованный журнал показов и рекламы не передан. Неполные группы не участвуют; недостающие оценки не заменяются нулями.',
         table(['Сценарий','Срез','Площадка','Точность по 5 позициям','Есть точный ответ','Карточек с unknown'],
               [[k[0], 'Первый' if k[1]=='1' else 'Повторный',k[2],interval(v['precision']),interval(v['success']),v['unknown']] for k,v in sorted(metrics.items())]),
         'Для одного сценария наличие точного ответа — индикатор 0% или 100%. Он не является оценкой частоты на большой выборке. По S019 у всех площадок есть подтверждённый точный ответ; утверждать, что одна площадка лучше другой, по этим данным нельзя. Параметр searchTerm в сохранённых ссылках Профи.ру не включает «на дому», что дополнительно ограничивает сопоставимость.',
         '## Покрытие по типам и площадкам',
         table(['Срез','Площадка','Тип','Плановых позиций','С URL','С полным итогом'],
               [[*k,len(rs),sum(bool(r['URL карточки']) for r in rs),sum(r['ID строки'] in final for r in rs)] for k,rs in sorted(coverage.items())]),
         '## Методика',
         'Точное совпадение: услуга 2 и условие «Да»; без заданного условия учитывается только услуга. Нижняя граница = число точных / 5. Верхняя добавляет явно размеченное unknown, если другой компонент не исключает точность. Услуги 0 и 1 либо условие «Нет» не дают точного совпадения. Наличие ответа — хотя бы одно совпадение. Для нескольких общих сценариев применяется одинаковый вес каждого сценария.',
         '## Решения по спорным карточкам',
         'Решения перенесены из согласованной книги, без изменения исходных оценок A и B. Приведённые основания принадлежат источнику; отдельная повторная проверка каждого архивного профиля этим расчётом не заменяется.',
         table(['ID','Расхождение','Итог услуги','Итог условия','Основание','Предложение'],
               [[r['ID строки'],r['Что не совпало'],r['Услуга итог'],r['Условие итог'] or 'Не задано',r['Доказательство / причина'],r['Что изменить']] for r in errors]),
         '## Проверка качества разметки']
    service=[r for r in rows if clean(r['Услуга A']) and clean(r['Услуга B'])]
    condition=[r for r in rows if clean(r['Условие запроса']) not in ('','без условия') and clean(r['Условие A']) and clean(r['Условие B'])]
    def agreement(rs,field):
        n=sum(clean(r[field+' A'])==clean(r[field+' B']) for r in rs)
        return f'{n}/{len(rs)} ({n/len(rs):.1%})' if rs else 'Нет пар оценок'
    out += [f"Совпадение исходных оценок услуги: {agreement(service,'Услуга')}. Условия: {agreement(condition,'Условие')}. Это совпадение записанных значений до итогового решения, а не доказательство независимого процесса.",
            'В листе «Разбор ошибок» источник помечает A как разметку ассистента, B как восстановленную из отчёта A/B. Для требования двух независимых участников нужно отдельно подтвердить происхождение исходных оценок. 45 пар составляют 9,5% от 475 собранных карточек; для 25% этого архива требуется 119 независимых пар. Засчитывать прежние 45 можно после подтверждения их происхождения.',
            '## Улучшение поиска и проверка',
            'Предложение: применять условие «на дому» к конкретной услуге исполнителя, используя отдельное поле подтверждённого выезда. Обоснование: S019-1-1-4 подтверждает замену насоса, но сведения о выезде относятся к электромонтажу; условие остаётся unknown. Аналогично важно различать вид техники и операцию, а не опираться на список поисковых ключевых слов.',
            'Проверка: на одинаковых запросах, городе и фильтрах собрать текущую версию и версию с новым фильтром. Независимо и вслепую разметить обе версии. На общих сценариях сравнить границы точности@5, долю сценариев с точным ответом, долю пустых выдач и доступность. Эффект улучшения пока не измерен.',
            '## Срезы и массовая обработка',
            'Первый и повторный архивы собраны, но в этой книге итоговые оценки относятся только к первому срезу. Изменение качества между срезами не рассчитывается. Наличие URL не доказывает успешную загрузку, органическую позицию или доступность выдачи. Пять незаполненных URL нельзя считать пустой выдачей без журнала.',
            'Интервалы по датам книги для сочетаний с единственной датой с каждой стороны: ' + ', '.join(f'{days} дн. — {n} пар' for days, n in sorted(interval_counts.items())) + '. Для сравнения подходят 7–10 календарных дней при сопоставимых условиях сбора.',
            table(['Сценарий', 'Площадка', 'Первый срез', 'Повторный срез', 'Дней'],
                  [pair for pair in pairs if not 7 <= pair[-1] <= 10]),
            'Для реальных показателей доступности, длины выдачи, повторов, Жаккара и стоимости обработки нужны нормализованный журнал и результаты участника 5. Интеграционный код принимает CSV и выводит их в Markdown. Синтетические замеры в отчёт не включены.',
            '## Состояние работы',
            'Согласование 15 спорных карточек получено и использовано. Готовы расчёт по итоговым полям, разбор ошибок, проверка покрытия и обоснование улучшения. Для завершения исследования остаются разметка полных выдач остальных сценариев и повторного среза, подтверждение органических позиций и условий сравнения, независимая двойная оценка требуемого объёма и реальные результаты массовой обработки.',
            f'Контрольная сумма источника SHA-256: `{hashlib.sha256(path.read_bytes()).hexdigest()}`.']
    return '\n\n'.join(out)+'\n'


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('workbook',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();args.output.write_text(render(args.workbook),encoding='utf-8')

if __name__=='__main__': main()
