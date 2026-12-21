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

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(700)

    return links[:5]



















async def parse_profi_ru(page, query: str) -> list[str]:
    """
    Сбор топ-5 органических карточек Профи.ру по СПб.
    Переключается во вкладку «Специалисты», находит первые 5 уникальных имён мастеров,
    открывает их анкеты, забирает прямые URL (с сохранением profileId) и возвращается в список.
    """
    await page.goto("https://profi.ru/geo-spb/", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2000)

    # 1. Вводим поисковый запрос в поле поиска и выбираем подсказку / нажимаем Enter
    search_input = page.locator(
        'input[placeholder*="Специалист"], input[placeholder*="Услуга"], input[type="search"]'
    ).first
    if await search_input.count() > 0 and await search_input.is_visible():
        await search_input.click()
        await search_input.fill(query)
        await page.wait_for_timeout(1500)

        suggestion = page.locator('[role="option"], [class*="suggest"] li, [class*="Suggest"] div').first
        if await suggestion.count() > 0 and await suggestion.is_visible():
            await suggestion.click()
        else:
            await page.keyboard.press("Enter")
        await page.wait_for_timeout(3000)

    # 2. Переходим во вкладку «Специалисты» (игнорируя анкету «Детали задачи»)
    if "tabName=PROFILES" not in page.url:
        menu_tab = page.locator("a, button, [role='tab'], div, span").filter(
            has_text=re.compile(r"^\s*Специалисты(\s+\d+)?\s*$")
        ).last

        if await menu_tab.count() > 0 and await menu_tab.is_visible():
            await menu_tab.click()
            await page.wait_for_timeout(2500)
        else:
            sep = "&" if "?" in page.url else "?"
            await page.goto(f"{page.url}{sep}tabName=PROFILES", wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2500)

    # 3. Прокручиваем ленту вниз, чтобы в DOM отрендерились минимум 5 карточек специалистов
    for _ in range(3):
        await page.mouse.wheel(0, 800)
        await page.wait_for_timeout(600)
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(600)

    list_url = page.url

    # 4. Находим ТОЛЬКО листовые элементы с именами вида "Александр Б." (без вложенных дублей div > span > a)
    unique_names = await page.evaluate("""() => {
        const nameRegex = /^[А-ЯЁ][а-яё]{1,20}\\s+[А-ЯЁ]\\.$/;
        const seen = new Set();
        const names = [];
        for (const el of document.querySelectorAll('a, h2, h3, span, div')) {
            // Пропускаем контейнеры, внутри которых есть другие теги с тем же текстом
            if (el.children.length > 0) continue;
            const txt = (el.innerText || '').trim();
            if (nameRegex.test(txt) && !seen.has(txt)) {
                seen.add(txt);
                names.push(txt);
            }
            if (names.length >= 7) break; // берём с небольшим запасом на случай скрытых карточек
        }
        return names;
    }""")

    links = []
    clicked_names = set()

    for person_name in unique_names:
        if len(links) >= 5:
            break
        if person_name in clicked_names:
            continue

        el = page.get_by_text(person_name, exact=True).first
        try:
            if await el.count() == 0 or not await el.is_visible():
                continue

            clicked_names.add(person_name)
            await el.scroll_into_view_if_needed()
            await page.wait_for_timeout(300)

            context = page.context
            pages_before = len(context.pages)

            await el.click(timeout=4000)
            await page.wait_for_timeout(2000)

            profile_url = None

            # Вариант А: карточка открылась в новой вкладке
            if len(context.pages) > pages_before:
                new_page = context.pages[-1]
                await new_page.wait_for_load_state("domcontentloaded", timeout=15000)
                profile_url = new_page.url.split("#")[0]
                await new_page.close()

            # Вариант Б: карточка открылась в текущей вкладке (или в шторке со сменой query-параметра profileId)
            else:
                current_url = page.url.split("#")[0]
                if current_url != list_url.split("#")[0]:
                    profile_url = current_url

                if page.url != list_url:
                    await page.go_back(wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(2000)

            # Проверяем, что URL относится к профилю (содержит /profile/ или profileId=) и не дублируется
            if (
                profile_url
                and ("/profile/" in profile_url or "profileId=" in profile_url)
                and profile_url not in links
            ):
                links.append(profile_url)
                print(f"    [Профи.ру] Найден профиль ({len(links)}/5): {person_name} -> {profile_url}")

        except Exception as e:
            print(f"    [Профи.ру] Пропуск '{person_name}': {e}")
            if page.url != list_url:
                await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(2000)
            continue

    # 5. Возвращаемся в начало списка «Специалисты» для чистого скриншота выдачи (4000px)
    if page.url != list_url:
        await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2000)

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)

    return links[:5]























async def parse_avito(page, query: str) -> list[str]:
    """
    Сбор топ-5 органических карточек Авито (Предложения услуг, Санкт-Петербург) по запросу.
    """
    url = f"https://www.avito.ru/sankt-peterburg/predlozheniya_uslug?q={quote(query)}"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)

    # Ждём появления карточек выдачи по стандартному маркеру Авито
    try:
        await page.wait_for_selector('[data-marker="item"], a[data-marker="item-title"]', timeout=50000)
    except Exception:
        pass
    await page.wait_for_timeout(2000)

    # Плавно прокручиваем вниз, чтобы загрузились ленивые картинки и карточки до 5-й позиции
    for _ in range(3):
        await page.mouse.wheel(0, 700)
        await page.wait_for_timeout(600)

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)

    # Извлекаем топ-5 органических ссылок на объявления (исключая рекламные/продвинутые блоки)
    links = await page.evaluate("""() => {
        const result = [];
        const items = Array.from(document.querySelectorAll('[data-marker="item"]'));

        for (const item of items) {
            // Пропускаем рекламные и продвинутые объявления
            const text = item.innerText || '';
            if (/\\b(реклама|продвинуто)\\b/i.test(text) || item.querySelector('[data-marker*="badge-title"]')) {
                // Если в блоке есть явная пометка рекламы — пропускаем
                if (/\\bреклама\\b/i.test(text)) continue;
            }

            const titleLink = item.querySelector('a[data-marker="item-title"]') || item.querySelector('a[href*="/sankt-peterburg/predlozheniya_uslug/"]');
            if (!titleLink) continue;

            const href = titleLink.href.split('?')[0].split('#')[0];
            if (href && !result.includes(href)) {
                result.push(href);
            }
            if (result.length >= 5) break;
        }

        // Резервный поиск напрямую по data-marker="item-title", если структура контейнера item изменилась
        if (result.length < 5) {
            for (const a of document.querySelectorAll('a[data-marker="item-title"]')) {
                const href = a.href.split('?')[0].split('#')[0];
                if (href && !result.includes(href)) {
                    result.push(href);
                }
                if (result.length >= 5) break;
            }
        }

        return result;
    }""")
    return links[:5]


PLATFORM_HANDLERS = {
    "Яндекс Исполнители": parse_yandex_services,
    "Профи.ру": parse_profi_ru,
    "Авито Услуги": parse_avito,
}