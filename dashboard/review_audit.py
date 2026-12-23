#!/usr/bin/env python3
"""Проверка полноты и согласия двух независимых таблиц разметки."""
import argparse
from collections import Counter
from pathlib import Path
import openpyxl


def clean(value):
    return '' if value is None else str(value).strip().lower().replace('ё', 'е')


def read(path, assessor):
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb['Разметка']
        rows = iter(ws.values)
        header = None
        for row in rows:
            if 'ID строки' in row:
                header = {str(v).strip(): i for i, v in enumerate(row) if v is not None}
                break
        required = ['ID строки', 'Площадка', 'Запрос', 'Условие запроса', 'Срез', f'Услуга {assessor}', f'Условие {assessor}', 'Доказательство / заметка']
        if not header or any(k not in header for k in required):
            raise ValueError(f'{path.name}: отсутствуют необходимые столбцы')
        result = {}
        for row in rows:
            def get(name):
                i = header[name]
                return row[i] if i < len(row) else None
            rid = get('ID строки')
            if not rid:
                continue
            rid = str(rid).strip()
            if rid in result:
                raise ValueError(f'{path.name}: повторяется ID {rid}')
            service, condition = clean(get(f'Услуга {assessor}')), clean(get(f'Условие {assessor}'))
            if service and service not in {'0', '1', '2', 'unknown'}:
                raise ValueError(f'{path.name}: некорректная оценка услуги для {rid}')
            if condition and condition not in {'да', 'нет', 'unknown'}:
                raise ValueError(f'{path.name}: некорректная оценка условия для {rid}')
            result[rid] = {'service': service, 'condition': condition,
                           'note': bool(clean(get('Доказательство / заметка'))),
                           'evidence': str(get('Доказательство / заметка') or ''),
                           'context': tuple(clean(get(k)) for k in ['Площадка', 'Запрос', 'Условие запроса', 'Срез'])}
        return result
    finally:
        wb.close()


def audit(a, b):
    common = set(a) & set(b)
    mismatch = [rid for rid in common if a[rid]['context'] != b[rid]['context']]
    if mismatch:
        raise ValueError(f'Контекст карточки не совпадает в A и B: {", ".join(sorted(mismatch)[:5])}')
    service = [rid for rid in common if a[rid]['service'] and b[rid]['service']]
    needs_condition = [rid for rid in common if a[rid]['context'][2] not in ('', 'без условия')]
    condition = [rid for rid in needs_condition if a[rid]['condition'] and b[rid]['condition']]
    def line(label, ids, field):
        agreed = sum(a[x][field] == b[x][field] for x in ids)
        percent = f'{agreed / len(ids):.1%}' if ids else 'не рассчитывается'
        return f'| {label} | {len(ids)} | {agreed if ids else "—"} | {percent} |'
    lines = ['# Проверка двух таблиц разметки', '', 'Согласие считается до обсуждения, только среди карточек с заполненными оценками обоих разметчиков. Пустая ячейка не равна unknown и не участвует в расчёте.', '',
             f'Карточек в A: {len(a)}; в B: {len(b)}; общих ID: {len(common)}. Только в A: {len(set(a)-set(b))}; только в B: {len(set(b)-set(a))}.', '',
             '| Показатель | A | B |', '|---|---:|---:|',
             f'| Заполнена оценка услуги | {sum(bool(r["service"]) for r in a.values())} | {sum(bool(r["service"]) for r in b.values())} |',
             f'| Заполнена оценка условия | {sum(bool(r["condition"]) for r in a.values())} | {sum(bool(r["condition"]) for r in b.values())} |',
             f'| Заполнено основание | {sum(r["note"] for r in a.values())} | {sum(r["note"] for r in b.values())} |', '',
             '| Согласие по полю | Двойных оценок | Совпало | Доля совпадений |', '|---|---:|---:|---:|',
             line('Услуга', service, 'service'), line('Условие при заданном ограничении', condition, 'condition'), '',
             f'Из общих карточек с заданным условием: {len(needs_condition)}. Независимые оценки не становятся итоговой разметкой автоматически: разногласия нужно обсудить и утвердить результат.',
             'Позиция в таблице не подтверждает органический порядок в выдаче. Для метрик топ-5 нужен журнал показов и рекламы.', '']
    disagreements = [(rid,field,a[rid][field],b[rid][field]) for field, ids in [('service', service), ('condition', condition)] for rid in sorted(ids) if a[rid][field] != b[rid][field]]
    if disagreements:
        lines += ['## Расхождения', '', '| ID | Поле | A | B |', '|---|---|---|---|']
        lines += [f'| {rid} | {"Услуга" if field == "service" else "Условие"} | {left} | {right} |' for rid,field,left,right in disagreements]
        lines.append('')
    return '\n'.join(lines)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('a',type=Path);parser.add_argument('b',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();args.output.write_text(audit(read(args.a,'A'),read(args.b,'B')),encoding='utf-8')


if __name__ == '__main__':
    main()
