"""Проверки границ unknown и исключения неполных пятёрок."""
from part4_report import bounds, complete_metrics


def row(service, condition='', required=False):
    return {'service': service, 'condition': condition,
            'context': ('площадка','запрос','на дому' if required else 'без условия','первый')}


def main():
    assert bounds(row('2')) == (1,1)
    assert bounds(row('2','unknown',True)) == (0,1)
    assert bounds(row('unknown','нет',True)) == (0,0)
    assert bounds(row('1','unknown',True)) == (0,0)
    assert bounds(row('unknown','unknown',True)) == (0,1)
    assert bounds(row('2','',True)) is None
    assert bounds(row('')) is None
    cards={f'S019-1-1-{i}':row('2') for i in range(1,5)}
    assert complete_metrics(cards) == {}
    cards['S019-1-1-5']=row('unknown')
    result=next(iter(complete_metrics(cards).values()))
    assert result['precision']==[0.8,1.0] and result['success']==[1,1]
    cards['S019-1-1-5']=row('')
    assert complete_metrics(cards)=={}
    print('Границы unknown и полнота пятёрок проверены.')


if __name__ == '__main__':
    main()
