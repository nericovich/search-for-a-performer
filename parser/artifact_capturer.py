import re
import json
import datetime
from pathlib import Path
from bs4 import BeautifulSoup


async def save_serp_screenshot(page, archive_dir: Path, serp_id: str, viewport_height: int | None = None) -> str:
    serp_folder = archive_dir / "serp"
    serp_folder.mkdir(parents=True, exist_ok=True)

    original_viewport = page.viewport_size
    if viewport_height and original_viewport:
        await page.set_viewport_size({"width": original_viewport["width"], "height": viewport_height})
        await page.wait_for_timeout(500)

    serp_rel = f"serp/{serp_id}.png"
    await page.screenshot(path=str(archive_dir / serp_rel), full_page=False)

    if viewport_height and original_viewport:
        await page.set_viewport_size(original_viewport)

    return serp_rel


async def capture_card_artifacts(page, archive_dir: Path, card_url: str, file_prefix: str) -> dict:
    """
    Открывает карточку, сохраняет HTML, JSON и PNG.
    Возвращает словарь с данными для API и строкой путей для Excel.
    """
    card_folder = archive_dir / "cards"
    card_folder.mkdir(parents=True, exist_ok=True)

    await page.goto(card_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2500)

    html_content = await page.content()
    soup = BeautifulSoup(html_content, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    clean_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))

    html_rel = f"cards/{file_prefix}.html"
    json_rel = f"cards/{file_prefix}.json"
    png_rel = f"cards/{file_prefix}.png"

    json_text = json.dumps(
        {
            "row_id": file_prefix,
            "file_prefix": file_prefix,
            "url": card_url,
            "collected_at": datetime.datetime.now().astimezone().isoformat(),
            "extracted_text": clean_text,
        },
        ensure_ascii=False,
        indent=2,
    )

    (archive_dir / html_rel).write_text(html_content, encoding="utf-8")
    (archive_dir / json_rel).write_text(json_text, encoding="utf-8")

    original_viewport = page.viewport_size
    is_avito = "avito.ru" in card_url
    if is_avito and original_viewport:
        await page.set_viewport_size({"width": original_viewport["width"], "height": 4200})
        await page.wait_for_timeout(500)

    await page.screenshot(path=str(archive_dir / png_rel), full_page=False)

    if is_avito and original_viewport:
        await page.set_viewport_size(original_viewport)

    return {
        "paths_str": f"{png_rel} | {html_rel} | {json_rel}",
        "png_rel": png_rel,
        "html": html_content,
        "json_text": json_text,
    }
