"""Проверка расчёта согласия и обработки пропусков."""
from review_audit import audit


def row(service='', condition='', requirement='без условия'):
    return {'service': service, 'condition': condition, 'note': True,
            'context': ('площадка', 'запрос', requirement, 'первый')}


def test_audit():
    a = {'s1': row('2'), 's2': row('unknown', 'да', 'на дому'), 's3': row()}
    b = {'s1': row('1'), 's2': row('unknown', 'unknown', 'на дому'), 's3': row('2')}
    report = audit(a, b)
    assert '| Услуга | 2 | 1 | 50.0% |' in report
    assert '| Условие при заданном ограничении | 1 | 0 | 0.0% |' in report
    assert '| s1 | Услуга | 2 | 1 |' in report
    assert '| s2 | Условие | да | unknown |' in report
    assert '| s3 |' not in report
    b['s1']['context'] = ('другая', 'запрос', 'без условия', 'первый')
    try:
        audit(a, b)
    except ValueError:
        pass
    else:
        raise AssertionError('Разные контексты должны приводить к ошибке')


if __name__ == '__main__':
    test_audit()
    print('Проверка согласия и пропусков пройдена.')
