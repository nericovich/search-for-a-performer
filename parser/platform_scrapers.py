import re
import logging
from urllib.parse import parse_qs, quote, urljoin, urlparse

logger = logging.getLogger(__name__)

async def parse_yandex_services(page, query: str) -> list[str]:
    """Сбор топ-5 органических карточек Яндекс Исполнители (Услуги) по СПб."""
    url = f"https://uslugi.yandex.ru/2-saint-petersburg/category?text={quote(query)}"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(3000)

    for _ in range(3):
        await page.mouse.wheel(0, 700)
        await page.wait_for_timeout(800)

    await page.mouse.wheel(0, -100000)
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

    await page.mouse.wheel(0, -100000)
    await page.wait_for_timeout(700)

    return links[:5]


async def parse_profi_ru(page, query: str) -> list[str | None]:
    """
    Сбор топ-5 органических карточек Профи.ру по СПб.
    Переключается во вкладку «Специалисты», находит первые пять позиций,
    открывает их анкеты, сохраняет URL и сохраняет недоступные позиции в исходном порядке.
    """
    await page.goto("https://profi.ru/geo-spb/", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2000)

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

    for _ in range(3):
        await page.mouse.wheel(0, 800)
        await page.wait_for_timeout(600)
    await page.mouse.wheel(0, -100000)
    await page.wait_for_timeout(600)

    list_url = page.url
    actual_query = parse_qs(urlparse(list_url).query).get("searchTerm", [""])[0]
    if " ".join(actual_query.casefold().split()) != " ".join(query.casefold().split()):
        raise RuntimeError(f"Профи.ру не подтвердил запрос: {actual_query!r}")

    names = page.get_by_text(re.compile(r"^[А-ЯЁ][а-яё]{1,20}\s+[А-ЯЁ]\.$"), exact=True)
    positions = []
    for index in range(await names.count()):
        candidate = names.nth(index)
        if await candidate.is_visible():
            positions.append((index, await candidate.inner_text()))
        if len(positions) == 5:
            break

    links = []
    for index, person_name in positions:
        links.append(None)
        el = names.nth(index)
        try:
            if await el.count() == 0 or not await el.is_visible() or await el.inner_text() != person_name:
                continue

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
            ):
                links[-1] = profile_url
                logger.info("Профи.ру: позиция %s, %s", len(links), profile_url)

        except Exception:
            logger.exception("Профи.ру: недоступная позиция %s (%s)", len(links), person_name)
            if page.url != list_url:
                await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(2000)
            continue

    if page.url != list_url:
        await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2000)

    await page.mouse.wheel(0, -100000)
    await page.wait_for_timeout(500)

    return links[:5]


async def parse_avito(page, query: str) -> list[str | None]:
    """
    Сбор топ-5 органических карточек Авито (Предложения услуг, Санкт-Петербург) по запросу.
    """
    url = f"https://www.avito.ru/sankt-peterburg/predlozheniya_uslug?q={quote(query)}"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)

    try:
        await page.wait_for_selector('[data-marker="item"], a[data-marker="item-title"]', timeout=50000)
    except Exception:
        pass
    await page.wait_for_timeout(2000)

    for _ in range(3):
        await page.mouse.wheel(0, 700)
        await page.wait_for_timeout(600)

    await page.mouse.wheel(0, -100000)
    await page.wait_for_timeout(500)

    links = []
    items = page.locator('[data-marker="item"]')
    for item in await items.all():
        if not await item.is_visible():
            continue
        text = await item.inner_text()
        if re.search(r"реклама|продвинуто", text, re.IGNORECASE):
            continue
        link = item.locator('a[data-marker="item-title"]').first
        href = await link.get_attribute("href") if await link.count() else None
        links.append(urljoin(page.url, href).split("?")[0].split("#")[0] if href else None)
        if len(links) == 5:
            break
    return links


PLATFORM_HANDLERS = {
    "Яндекс Исполнители": parse_yandex_services,
    "Профи.ру": parse_profi_ru,
    "Авито Услуги": parse_avito,
}