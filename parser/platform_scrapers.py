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
    """Сбор выдачи Профи.ру с ожиданием загрузки результатов для длинных запросов."""
    await page.goto("https://profi.ru/geo-spb/", wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2000)

    search_input = page.locator(
        'input[placeholder*="Специалист"], input[placeholder*="Услуга"], input[type="search"]'
    ).first

    if await search_input.count() > 0 and await search_input.is_visible():
        await search_input.click()
        await search_input.fill("")
        await search_input.type(query, delay=35)
        await page.wait_for_timeout(1500)

        # Сначала пробуем явную кнопку "Найти", затем Enter
        find_btn = page.locator('button[type="submit"], button:has-text("Найти")').first
        url_before_search = page.url

        if await find_btn.count() > 0 and await find_btn.is_visible():
            await find_btn.click()
        else:
            await page.keyboard.press("Enter")

        # Если страница не начала переход (например, нужно выбрать подсказку) — пробуем Enter ещё раз
        await page.wait_for_timeout(1500)
        if page.url == url_before_search:
            await search_input.focus()
            await page.keyboard.press("Enter")

        # Ждём реального изменения URL или появления контента вместо фиксированного sleep
        try:
            await page.wait_for_url(lambda u: u != url_before_search, timeout=15000)
        except Exception:
            pass

    # Переключаемся на вкладку «Специалисты», если ещё не на ней
    if "tabName=PROFILES" not in page.url:
        menu_tab = page.locator("a, button, [role='tab'], div, span").filter(
            has_text=re.compile(r"^\s*Специалисты(\s+\d+)?\s*$")
        ).last

        if await menu_tab.count() > 0 and await menu_tab.is_visible():
            await menu_tab.click()
        else:
            sep = "&" if "?" in page.url else "?"
            await page.goto(f"{page.url}{sep}tabName=PROFILES", wait_until="domcontentloaded", timeout=30000)

    # Ждём появления хотя бы одной карточки/имени специалиста (до 20 секунд)
    try:
        await page.wait_for_function(
            """() => {
                const nameRegex = /^[А-ЯЁ][а-яё]{1,20}\s+[А-ЯЁ]\.$/;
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
        await page.wait_for_timeout(1200)
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(1000)

    list_url = page.url
    serp_html = await page.content()

    candidates = await page.evaluate("""() => {
        const nameRegex = /^[А-ЯЁ][а-яё]{1,20}\s+[А-ЯЁ]\.$/;
        const seen = new Set();
        const res = [];
        for (const el of document.querySelectorAll('a, h2, h3, span, div')) {
            if (el.children.length > 0) continue;
            const txt = (el.innerText || '').trim();
            if (nameRegex.test(txt) && !seen.has(txt)) {
                seen.add(txt);
                const card = el.closest('[class*="profile"], [class*="card"], article, li') || el.parentElement?.parentElement;
                const cardText = card ? card.innerText : '';
                let isAd = false;
                let comment = null;
                if (/\bпродвинуто\b/i.test(cardText)) {
                    isAd = true;
                    comment = 'Продвинуто';
                } else if (/\b(реклама|промо)\b/i.test(cardText)) {
                    isAd = true;
                    comment = 'Реклама';
                }
                res.push({ name: txt, is_ad: isAd, comment: comment });
            }
            if (res.length >= 8) break;
        }
        return res;
    }""")

    items = []
    seen_urls = set()

    for cand in candidates:
        organic_count = sum(1 for i in items if not i["is_ad"])
        if organic_count >= 5:
            break

        person_name = cand["name"]
        el = page.get_by_text(person_name, exact=True).first
        try:
            if await el.count() == 0 or not await el.is_visible():
                continue

            await el.scroll_into_view_if_needed()
            await page.wait_for_timeout(1000)

            context = page.context
            pages_before = len(context.pages)

            await el.click(modifiers=["Control"], timeout=8000)
            await page.wait_for_timeout(2500)

            profile_url = None
            if len(context.pages) > pages_before:
                new_page = context.pages[-1]
                await new_page.wait_for_load_state("domcontentloaded", timeout=15000)
                profile_url = new_page.url.split("#")[0]
                await new_page.close()
            else:
                current_url = page.url.split("#")[0]
                if current_url != list_url.split("#")[0]:
                    profile_url = current_url
                if page.url != list_url:
                    await page.go_back(wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(1500)

            if (
                profile_url
                and ("/profile/" in profile_url or "profileId=" in profile_url)
                and profile_url not in seen_urls
            ):
                seen_urls.add(profile_url)
                items.append({
                    "position": len(items) + 1,
                    "url": profile_url,
                    "is_ad": cand["is_ad"],
                    "comment": cand["comment"],
                    "provider_id": _extract_provider_id(profile_url, "Профи.ру"),
                })
                print(f"    [Профи.ру] ({len(items)}) {person_name} [ad={cand['is_ad']}] -> {profile_url}")

        except Exception as e:
            print(f"    [Профи.ру] Пропуск '{person_name}': {e}")
            if page.url != list_url:
                await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(1500)

    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)

    return {"serp_url": list_url, "serp_html": serp_html, "items": items}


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