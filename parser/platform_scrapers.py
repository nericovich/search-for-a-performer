import re
from urllib.parse import quote


def _extract_provider_id(url: str, platform: str) -> str:
    """Извлекает ID исполнителя/объявления из URL."""
    clean = url.split("?")[0].rstrip("/")
    if platform == "Профи.ру":
        m = re.search(r"profileId=([^&]+)", url)
        if m:
            return m.group(1)
    return clean.split("/")[-1]


async def parse_yandex_services(page, query: str) -> dict:
    """Сбор выдачи Яндекс Исполнители с определением рекламы и продвижения."""
    url = f"https://uslugi.yandex.ru/2-saint-petersburg/category?text={quote(query)}"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(3000)

    for _ in range(3):
        await page.mouse.wheel(0, 700)
        await page.wait_for_timeout(800)

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(700)

    serp_html = await page.content()
    serp_url = page.url

    raw_items = await page.evaluate("""() => {
        const anchors = Array.from(document.querySelectorAll('a[href*="/profile/"]'));
        const seen = new Set();
        const items = [];
        for (const a of anchors) {
            const cleanUrl = a.href.split('?')[0];
            if (seen.has(cleanUrl)) continue;
            seen.add(cleanUrl);

            const card = a.closest('[data-testid*="worker"], [class*="WorkerCard"], article, li');
            const text = card ? card.innerText : '';
            let isAd = false;
            let comment = null;

            if (/\bпродвинуто\b/i.test(text)) {
                isAd = true;
                comment = 'Продвинуто';
            } else if (/\b(реклама|промо)\b/i.test(text)) {
                isAd = true;
                comment = 'Реклама';
            }

            items.push({ url: cleanUrl, is_ad: isAd, comment: comment });
            const organicCount = items.filter(i => !i.is_ad).length;
            if (organicCount >= 5) break;
        }
        return items;
    }""")

    for idx, item in enumerate(raw_items, start=1):
        item["position"] = idx
        item["provider_id"] = _extract_provider_id(item["url"], "Яндекс Исполнители")

    return {"serp_url": serp_url, "serp_html": serp_html, "items": raw_items}


async def parse_profi_ru(page, query: str) -> dict:
    """Сбор выдачи Профи.ру через категорию ремонта бытовой техники без снятия скриншотов."""
    start_url = "https://profi.ru/geo-spb/remont/byttehnika/remont-bytovoi-tehniki/"
    await page.goto(start_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2000)

    # 1. Нажимаем кнопку «Найти мастера»
    find_master_btn = page.locator('a:has-text("Найти мастера"), button:has-text("Найти мастера")').first
    if await find_master_btn.count() > 0 and await find_master_btn.is_visible():
        await find_master_btn.click()
        await page.wait_for_timeout(2000)

    # 2. Если вылезло окно выбора заказа — нажимаем «Новая задача»
    new_task_btn = page.locator(
        'button:has-text("Новая задача"), a:has-text("Новая задача"), '
        '[role="button"]:has-text("Новая задача"), div:has-text("Новая задача")'
    ).last
    try:
        if await new_task_btn.count() > 0 and await new_task_btn.is_visible():
            await new_task_btn.click()
            await page.wait_for_timeout(1500)
    except Exception:
        pass

    # 3. Вводим поисковый запрос в поле ввода
    search_input = page.locator(
        'textarea, input[type="text"], input[type="search"], '
        'input[placeholder*="задач"], input[placeholder*="Услуга"], input[placeholder*="Специалист"]'
    ).first

    if await search_input.count() > 0 and await search_input.is_visible():
        await search_input.click()
        await search_input.fill("")
        await search_input.type(query, delay=35)
        await page.wait_for_timeout(1200)

        # 4. Нажимаем кнопку «Продолжить» (или Enter)
        continue_btn = page.locator(
            'button:has-text("Продолжить"), a:has-text("Продолжить"), button[type="submit"]'
        ).first
        url_before = page.url

        if await continue_btn.count() > 0 and await continue_btn.is_visible():
            await continue_btn.click()
        else:
            await page.keyboard.press("Enter")

        try:
            await page.wait_for_url(lambda u: u != url_before, timeout=15000)
        except Exception:
            await page.wait_for_timeout(2500)

    # 5. Переключаемся на раздел «Специалисты», если ещё не на нём
    if "tabName=PROFILES" not in page.url:
        menu_tab = page.locator("a, button, [role='tab'], div, span").filter(
            has_text=re.compile(r"^\s*Специалисты(\s+\d+)?\s*$")
        ).last

        if await menu_tab.count() > 0 and await menu_tab.is_visible():
            await menu_tab.click()
            await page.wait_for_timeout(2000)
        else:
            sep = "&" if "?" in page.url else "?"
            await page.goto(f"{page.url}{sep}tabName=PROFILES", wait_until="domcontentloaded", timeout=30000)

    # Ждём появления карточек специалистов
    try:
        await page.wait_for_function(
            """() => {
                const nameRegex = /^[А-ЯЁ][а-яё]{1,20}\\s+[А-ЯЁ]\\.$/;
                for (const el of document.querySelectorAll('a, h2, h3, span, div')) {
                    if (el.children.length === 0 && nameRegex.test((el.innerText || '').trim())) {
                        return true;
                    }
                }
                return false;
            }""",
            timeout=20000,
        )
    except Exception:
        await page.wait_for_timeout(3000)

    for _ in range(3):
        await page.mouse.wheel(0, 800)
        await page.wait_for_timeout(1000)
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(800)

    list_url = page.url
    serp_html = await page.content()

    # Сразу собираем ссылки из DOM без кликов и открытий вкладок
    raw_items = await page.evaluate("""() => {
        const nameRegex = /^[А-ЯЁ][а-яё]{1,20}\\s+[А-ЯЁ]\\.$/;
        const seen = new Set();
        const items = [];

        for (const el of document.querySelectorAll('a, h2, h3, span, div')) {
            if (el.children.length > 0) continue;
            const txt = (el.innerText || '').trim();
            if (!nameRegex.test(txt)) continue;

            const card = el.closest('[class*="profile"], [class*="card"], article, li') || el.parentElement?.parentElement;
            if (!card) continue;

            let profileUrl = null;
            const link = el.closest('a[href]') || card.querySelector('a[href*="/profile/"], a[href*="profileId="]');
            if (link && link.href) {
                profileUrl = link.href.split('#')[0];
            } else {
                const html = card.outerHTML;
                const match = html.match(/profileId=([A-Za-z0-9_-]+)/);
                if (match) {
                    profileUrl = `${window.location.origin}/profile/${match[1]}/`;
                }
            }

            if (!profileUrl || seen.has(profileUrl)) continue;
            seen.add(profileUrl);

            const cardText = card.innerText || '';
            let isAd = false;
            let comment = null;
            if (/\\bпродвинуто\\b/i.test(cardText)) {
                isAd = true;
                comment = 'Продвинуто';
            } else if (/\\b(реклама|промо)\\b/i.test(cardText)) {
                isAd = true;
                comment = 'Реклама';
            }

            items.push({ url: profileUrl, is_ad: isAd, comment: comment });
            const organicCount = items.filter(i => !i.is_ad).length;
            if (organicCount >= 5) break;
        }
        return items;
    }""")

    for idx, item in enumerate(raw_items, start=1):
        item["position"] = idx
        item["provider_id"] = _extract_provider_id(item["url"], "Профи.ру")

    return {"serp_url": list_url, "serp_html": serp_html, "items": raw_items}


async def parse_avito(page, query: str) -> dict:
    """Сбор выдачи Авито с разделением пометки 'Реклама' и 'Продвинуто'."""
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

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)

    serp_html = await page.content()
    serp_url = page.url

    raw_items = await page.evaluate("""() => {
        const result = [];
        const seen = new Set();
        const items = Array.from(document.querySelectorAll('[data-marker="item"]'));

        for (const item of items) {
            const titleLink = item.querySelector('a[data-marker="item-title"]') || item.querySelector('a[href*="/sankt-peterburg/predlozheniya_uslug/"]');
            if (!titleLink) continue;

            const href = titleLink.href.split('?')[0].split('#')[0];
            if (!href || seen.has(href)) continue;
            seen.add(href);

            const text = item.innerText || '';
            let isAd = false;
            let comment = null;

            if (/\bпродвинуто\b/i.test(text)) {
                isAd = true;
                comment = 'Продвинуто';
            } else if (/\bреклама\b/i.test(text)) {
                isAd = true;
                comment = 'Реклама';
            }

            result.push({ url: href, is_ad: isAd, comment: comment });
            const organicCount = result.filter(i => !i.is_ad).length;
            if (organicCount >= 5) break;
        }
        return result;
    }""")

    for idx, item in enumerate(raw_items, start=1):
        item["position"] = idx
        item["provider_id"] = _extract_provider_id(item["url"], "Авито Услуги")

    return {"serp_url": serp_url, "serp_html": serp_html, "items": raw_items}


PLATFORM_HANDLERS = {
    "Яндекс Исполнители": parse_yandex_services,
    "Профи.ру": parse_profi_ru,
    "Авито Услуги": parse_avito,
}