import re
from urllib.parse import quote

async def parse_yandex_services(page, query: str) -> list[str]:
    """Сбор топ-5 органических карточек Яндекс Исполнители (Услуги) по СПб."""
    url = f"https://uslugi.yandex.ru/2-saint-petersburg/category?text={quote(query)}"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(3000)

    # Прокручиваем страницу вниз, чтобы подгрузились 4-я и 5-я карточки
    for _ in range(3):
        await page.mouse.wheel(0, 700)
        await page.wait_for_timeout(800)

    # Возвращаемся в начало выдачи для чистого скриншота
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(700)

    links = await page.evaluate("""() => {
        const anchors = Array.from(document.querySelectorAll('a[href*="/profile/"]'));
        const result = [];
        for (const a of anchors) {
            const card = a.closest('[data-testid*="worker"], [class*="WorkerCard"], article, li');
            if (card && /реклама|промо/i.test(card.innerText)) continue;
            const cleanUrl = a.href.split('?')[0];
            if (!result.includes(cleanUrl)) result.push(cleanUrl);
            if (result.length >= 5) break;
        }
        return result;
    }""")
    return links[:5]




async def _extract_profi_links(page) -> list[str]:
    """Извлекает уникальные ссылки на анкеты Профи.ру со страницы."""
    return await page.evaluate("""() => {
        const anchors = Array.from(document.querySelectorAll('a[href*="/profile/"]'));
        const result = [];
        for (const a of anchors) {
            const href = a.href.split('?')[0].split('#')[0];
            const match = href.match(/^(https?:\\/\\/(?:spb\\.)?profi\\.ru\\/profile\\/[^/?#]+\\/?)/);
            if (match) {
                const profileUrl = match[1];
                if (!result.includes(profileUrl)) {
                    result.push(profileUrl);
                }
            }
        }
        return result;
    }""")


async def parse_profi_ru(page, query: str) -> list[str]:
    """
    Сбор топ-5 органических карточек Профи.ру по СПб.
    Проходит/пропускает анкету после поиска и нажимает «Посмотреть ещё ↓» для раскрытия 5+ карточек.
    """
    await page.goto("https://spb.profi.ru/", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2000)

    # 1. Вводим поисковый запрос в поле поиска на главной странице
    search_input = page.locator(
        'input[placeholder*="Специалист"], input[placeholder*="Услуга"], input[type="search"]'
    ).first
    if await search_input.count() > 0 and await search_input.is_visible():
        await search_input.click()
        await search_input.fill(query)
        await page.wait_for_timeout(1200)
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(3000)

        # 2. Прокликиваем шаги анкеты (квиза), если она открылась
        for _ in range(6):
            if len(await _extract_profi_links(page)) >= 3:
                break
            skip_btn = page.locator(
                'button:has-text("Пропустить"), '
                'button:has-text("Не знаю"), '
                'button:has-text("Показать специалистов"), '
                'button:has-text("Смотреть анкеты"), '
                'button:has-text("Далее")'
            ).first
            if await skip_btn.count() > 0 and await skip_btn.is_visible():
                await skip_btn.click()
                await page.wait_for_timeout(1500)
            else:
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(500)
                break

    # Если после квиза мы не попали на страницу со списком профилей — открываем каталог ремонта СПб
    if len(await _extract_profi_links(page)) == 0:
        await page.goto("https://spb.profi.ru/remont/", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(2500)

    # 3. Ищем кнопку «Посмотреть ещё» (как на скриншоте под 3-й карточкой) и кликаем физически по координатам
    for _ in range(6):
        links = await _extract_profi_links(page)

        # Ищем элемент с текстом "Посмотреть ещё" или "Показать ещё" (без учёта регистров и пробелов)
        more_btn = page.locator("text=/посмотреть\\s+ещ[её]/i").first

        if await more_btn.count() > 0:
            try:
                await more_btn.scroll_into_view_if_needed()
                await page.wait_for_timeout(600)
                box = await more_btn.bounding_box()
                if box and box["width"] > 0 and box["height"] > 0:
                    # Физический клик мышью по центру кнопки гарантирует срабатывание React-обработчиков
                    await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                else:
                    await more_btn.click(force=True)
                await page.wait_for_timeout(2500)
            except Exception:
                break
        else:
            break

    # 4. Позиционируем экран по началу списка карточек для скриншота высотой 4000px
    await page.evaluate("window.scrollTo(0, 1500)")
    await page.wait_for_timeout(600)

    links = await _extract_profi_links(page)
    return links[:5]



async def parse_youdo(page, query: str) -> list[str]:
    """Сбор топ-5 органических карточек исполнителей YouDo по СПб."""
    url = f"https://youdo.com/executors?q={quote(query)}"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(4000)

    links = await page.evaluate("""() => {
        const anchors = Array.from(document.querySelectorAll('a[href]'));
        const result = [];
        for (const a of anchors) {
            const href = a.href.split('?')[0];
            // Профили исполнителей на YouDo имеют формат /u1234567
            if (/youdo\\.com\\/u\\d+$/.test(href)) {
                if (!result.includes(href)) result.push(href);
            }
            if (result.length >= 5) break;
        }
        return result;
    }""")
    return links[:5]


PLATFORM_HANDLERS = {
    "Яндекс Исполнители": parse_yandex_services,
    "Профи.ру": parse_profi_ru,
    "YouDo": parse_youdo,
}