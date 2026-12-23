from lxml import html
from position_audit import avito_page, correct, profi_page


def main():
    positions = range(1, 6)
    run = dict(results=[dict(position=i, url=f'https://www.avito.ru/{i}', is_ad=False) for i in positions],
               documents=[dict(kind='html', sha256='digest')],
               organic_top5=[dict(position=i, state='filled') for i in positions])
    for marked, verified in [([], 5), ([2, 3, 5], 1), ([1], 0)]:
        page = html.fromstring('<main>' + ''.join(
            f'<div data-marker="item"><a data-marker="item-title" href="/{i}?x=1">Услуга</a>'
            f'<span>{"Продвинуто" if i in marked else ""}</span></div>' for i in positions) + '</main>')
        audit = avito_page(page, run, 'digest')
        updated = correct(run, audit)
        assert [s['state'] for s in updated['organic_top5']] == ['filled']*verified + ['unknown']*(5-verified)
        assert all(c['is_ad'] is False for c in run['results'])
        assert sum(c['is_ad'] is None for c in updated['results']) == len(marked)
    page = html.fromstring('<main><div class="Profile_common_container"><a href="/profile/abc/reviews/"></a>'
                           '<h1 data-testid="profile_prep_name">Имя</h1><h3 data-testid="profileAboutTitle">'
                           'О себе</h3><div class="markdown">Описание</div></div></main>')
    assert profi_page(page, '?profileId=abc')['description']
    assert not profi_page(page, '?profileId=xyz')['name']
    print('Проверены порядок Авито и привязка анкеты Профи.ру.')


if __name__ == '__main__':
    main()
