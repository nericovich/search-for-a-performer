import re
from typing import Any
from urllib.parse import quote


def _extract_provider_id(url: str, platform: str) -> str:
    clean_url = url.split("?")[0].rstrip("/")
    if platform == "Профи.ру":
        match = re.search(r"profileId=([^&]+)", url)
        if match:
            return match.group(1)
    return clean_url.split("/")[-1]


async def _scroll_page(page, steps: int = 3, delta_y: int = 700, delay_ms: int = 700) -> None:
    for _ in range(steps):
        await page.mouse.wheel(0, delta_y)
        await page.wait_for_timeout(delay_ms)

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(600)


def _enrich_items(raw_items: list[dict[str, Any]], platform: str) -> list[dict[str, Any]]:
    for idx, item in enumerate(raw_items, start=1):
        item["position"] = idx
        item["provider_id"] = _extract_provider_id(item["url"], platform)
    return raw_items


async def _is_profi_query_accepted(page, query: str, url_before: str) -> bool:
    if page.url != url_before and "tabName=" in page.url:
        return True

    if page.url != url_before and "/remont-bytovoi-tehniki/" not in page.url:
        return True

    profiles_tab = page.locator("a, button, [role='tab'], div, span").filter(
        has_text=re.compile(r"^\s*Специалисты(\s+\d+)?\s*$")
    ).first
    if await profiles_tab.count() > 0 and await profiles_tab.is_visible():
        return True

    # Иногда URL обновляется с задержкой, но текст запроса уже отображается в шапке выдачи
    query_prefix = query.strip()[:25]
    if query_prefix:
        header_match = page.locator("h1, h2, [class*='header'], [class*='title']").filter(
            has_text=re.compile(re.escape(query_prefix), re.IGNORECASE)
        ).first
        if await header_match.count() > 0 and await header_match.is_visible():
            return True

    return False


async def parse_yandex_services(page, query: str) -> dict[str, Any]:
    platform = "Яндекс Исполнители"
    url = f"https://uslugi.yandex.ru/2-saint-petersburg/category?text={quote(query)}"

    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(3000)
    await _scroll_page(page, steps=3, delta_y=700, delay_ms=800)

    serp_html = await page.content()
    serp_url = page.url

    raw_items = await page.evaluate("""() => {
        const detectAd = (text) => {
            if (/\\bпродвинуто\\b/i.test(text)) return { isAd: true, comment: 'Продвинуто' };
            if (/\\b(реклама|промо)\\b/i.test(text)) return { isAd: true, comment: 'Реклама' };
            return { isAd: false, comment: null };
        };

        const seen = new Set();
        const items = [];
        const anchors = Array.from(document.querySelectorAll('a[href*="/profile/"]'));

        for (const anchor of anchors) {
            const profileUrl = anchor.href.split('?')[0];
            if (!profileUrl || seen.has(profileUrl)) continue;
            seen.add(profileUrl);

            const card = anchor.closest('[data-testid*="worker"], [class*="WorkerCard"], article, li');
            const cardText = card ? card.innerText : '';
            const { isAd, comment } = detectAd(cardText);

            items.push({ url: profileUrl, is_ad: isAd, comment });
            // Рекламные карточки не учитываются в лимите топ-5 органики
            if (items.filter((i) => !i.is_ad).length >= 5) break;
        }
        return items;
    }""")

    return {
        "serp_url": serp_url,
        "serp_html": serp_html,
        "items": _enrich_items(raw_items, platform),
    }


async def parse_profi_ru(page, query: str) -> dict[str, Any]:
    platform = "Профи.ру"
    start_url = "https://profi.ru/geo-spb/remont/byttehnika/remont-bytovoi-tehniki/"

    await page.goto(start_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2000)

    find_master_btn = page.locator(
        'a:has-text("Найти мастера"), button:has-text("Найти мастера")'
    ).first
    if await find_master_btn.count() > 0 and await find_master_btn.is_visible():
        await find_master_btn.click()
        await page.wait_for_timeout(2000)

    # При наличии черновика заказа появляется промежуточное модальное окно выбора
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

    search_input = page.locator(
        'textarea, input[type="text"], input[type="search"], '
        'input[placeholder*="задач"], input[placeholder*="Услуга"], input[placeholder*="Специалист"]'
    ).first

    if await search_input.count() == 0 or not await search_input.is_visible():
        raise RuntimeError(f"Профи.ру: поле ввода запроса не найдено (url={page.url})")

    accepted = False
    for attempt in range(2):
        url_before = page.url
        await search_input.click()
        await search_input.fill("")
        await search_input.type(query, delay=40)
        await page.wait_for_timeout(1500)

        continue_btn = page.locator(
            'button:has-text("Продолжить"), a:has-text("Продолжить"), button[type="submit"]'
        ).first

        if await continue_btn.count() > 0 and await continue_btn.is_visible():
            await continue_btn.click()
        else:
            await page.keyboard.press("Enter")

        try:
            await page.wait_for_url(lambda u: u != url_before, timeout=12000)
        except Exception:
            await page.wait_for_timeout(2000)

        if await _is_profi_query_accepted(page, query, url_before):
            accepted = True
            break

        await page.wait_for_timeout(1500)

    if not accepted:
        raise RuntimeError(
            f"Профи.ру не принял поисковый запрос «{query}» после 2 попыток (url={page.url})"
        )

    if "tabName=PROFILES" not in page.url:
        menu_tab = page.locator("a, button, [role='tab'], div, span").filter(
            has_text=re.compile(r"^\s*Специалисты(\s+\d+)?\s*$")
        ).last

        if await menu_tab.count() > 0 and await menu_tab.is_visible():
            await menu_tab.click()
            await page.wait_for_timeout(2000)
        else:
            separator = "&" if "?" in page.url else "?"
            await page.goto(
                f"{page.url}{separator}tabName=PROFILES",
                wait_until="domcontentloaded",
                timeout=30000,
            )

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

    await _scroll_page(page, steps=3, delta_y=800, delay_ms=1000)

    serp_url = page.url
    serp_html = await page.content()

    raw_items = await page.evaluate("""() => {
        const detectAd = (text) => {
            if (/\\bпродвинуто\\b/i.test(text)) return { isAd: true, comment: 'Продвинуто' };
            if (/\\b(реклама|промо)\\b/i.test(text)) return { isAd: true, comment: 'Реклама' };
            return { isAd: false, comment: null };
        };

        const nameRegex = /^[А-ЯЁ][а-яё]{1,20}\\s+[А-ЯЁ]\\.$/;
        const seen = new Set();
        const items = [];

        for (const el of document.querySelectorAll('a, h2, h3, span, div')) {
            if (el.children.length > 0) continue;
            const text = (el.innerText || '').trim();
            if (!nameRegex.test(text)) continue;

            const card = el.closest('[class*="profile"], [class*="card"], article, li')
                || el.parentElement?.parentElement;
            if (!card) continue;

            let profileUrl = null;
            const link = el.closest('a[href]')
                || card.querySelector('a[href*="/profile/"], a[href*="profileId="]');

            if (link && link.href) {
                profileUrl = link.href.split('#')[0];
            } else {
                // В некоторых карточках ссылка спрятана в атрибутах разметки без тега <a>
                const match = card.outerHTML.match(/profileId=([A-Za-z0-9_-]+)/);
                if (match) {
                    profileUrl = `${window.location.origin}/profile/${match[1]}/`;
                }
            }

            if (!profileUrl || seen.has(profileUrl)) continue;
            seen.add(profileUrl);

            const cardText = card.innerText || '';
            const { isAd, comment } = detectAd(cardText);

            items.push({ url: profileUrl, is_ad: isAd, comment });
            if (items.filter((i) => !i.is_ad).length >= 5) break;
        }
        return items;
    }""")

    return {
        "serp_url": serp_url,
        "serp_html": serp_html,
        "items": _enrich_items(raw_items, platform),
    }


async def parse_avito(page, query: str) -> dict[str, Any]:
    platform = "Авито Услуги"
    url = f"https://www.avito.ru/sankt-peterburg/predlozheniya_uslug?q={quote(query)}"

    await page.goto(url, wait_until="domcontentloaded", timeout=45000)

    try:
        await page.wait_for_selector(
            '[data-marker="item"], a[data-marker="item-title"]',
            timeout=50000,
        )
    except Exception:
        pass

    await page.wait_for_timeout(2000)
    await _scroll_page(page, steps=3, delta_y=700, delay_ms=600)

    serp_html = await page.content()
    serp_url = page.url

    raw_items = await page.evaluate("""() => {
        const detectAd = (text) => {
            if (/\\bпродвинуто\\b/i.test(text)) return { isAd: true, comment: 'Продвинуто' };
            if (/\\bреклама\\b/i.test(text)) return { isAd: true, comment: 'Реклама' };
            return { isAd: false, comment: null };
        };

        const seen = new Set();
        const items = [];
        const cards = Array.from(document.querySelectorAll('[data-marker="item"]'));

        for (const card of cards) {
            const titleLink = card.querySelector('a[data-marker="item-title"]')
                || card.querySelector('a[href*="/sankt-peterburg/predlozheniya_uslug/"]');
            if (!titleLink) continue;

            const profileUrl = titleLink.href.split('?')[0].split('#')[0];
            if (!profileUrl || seen.has(profileUrl)) continue;
            seen.add(profileUrl);

            const cardText = card.innerText || '';
            const { isAd, comment } = detectAd(cardText);

            items.push({ url: profileUrl, is_ad: isAd, comment });
            if (items.filter((i) => !i.is_ad).length >= 5) break;
        }
        return items;
    }""")

    return {
        "serp_url": serp_url,
        "serp_html": serp_html,
        "items": _enrich_items(raw_items, platform),
    }


PLATFORM_HANDLERS = {
    "Яндекс Исполнители": parse_yandex_services,
    "Профи.ру": parse_profi_ru,
    "Авито Услуги": parse_avito,
}
