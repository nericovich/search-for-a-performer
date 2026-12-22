import os
import re
import asyncio
import argparse
import datetime
import importlib
from pathlib import Path

import openpyxl
from dotenv import load_dotenv
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

excel_io = importlib.import_module("excel_io")
scrapers = importlib.import_module("platform_scrapers")
capturer = importlib.import_module("artifact_capturer")
uploader = importlib.import_module("yadisk_uploader")

load_dotenv()

EXCEL_PATH = os.getenv("EXCEL_FILE", "Качество поиска — Санкт-Петербург.xlsx")
DEFAULT_SLICE = os.getenv("TARGET_SLICE", "Первый")
DEFAULT_SCENARIOS = os.getenv("TARGET_SCENARIOS", "")
YD_TOKEN = os.getenv("YANDEX_DISK_TOKEN")
YD_REMOTE_FOLDER = "/Search_Quality_Archive"
PLATFORM_SERP_HEIGHTS = {
    "Яндекс Исполнители": 2300,
    "Профи.ру": 6000,
    "Авито Услуги": 2200,
}

def parse_scenario_filter(raw_items: list[str] | None) -> set[str] | None:
    """
    Преобразует ввод вида ['S001', 'S003', 'S005-S008'] в множество {'S001', 'S003', 'S005', 'S006', 'S007', 'S008'}.
    Если список пуст — возвращает None (обрабатываются все доступные сценарии среза).
    """
    if not raw_items:
        return None

    result = set()
    for token in raw_items:
        for part in token.replace(",", " ").split():
            part = part.strip().upper()
            if not part:
                continue
            range_match = re.fullmatch(r"S(\d+)-S?(\d+)", part)
            if range_match:
                start_num = int(range_match.group(1))
                end_num = int(range_match.group(2))
                for num in range(min(start_num, end_num), max(start_num, end_num) + 1):
                    result.add(f"S{num:03d}")
            else:
                result.add(part)
    return result or None


def parse_cli_args():
    parser = argparse.ArgumentParser(description="Парсер карточек исполнителей по сценариям")
    parser.add_argument(
        "--slice",
        "-s",
        default=DEFAULT_SLICE,
        choices=["Первый", "Повторный"],
        help="Срез прогона: Первый или Повторный",
    )
    parser.add_argument(
        "--scenarios",
        "-g",
        nargs="+",
        default=[DEFAULT_SCENARIOS] if DEFAULT_SCENARIOS else None,
        help="ID сценариев или диапазоны (например: S001 S003 или S001-S005). Если не указано — берутся все.",
    )
    parser.add_argument("--workbook", type=Path, default=Path(EXCEL_PATH), help="Путь к рабочей копии Excel")
    parser.add_argument("--dry-run", action="store_true", help="Показать план без браузера и записи файлов")
    parser.add_argument("--pause", action="store_true", help="Дождаться Enter после открытия Авито")
    return parser.parse_args()


async def main():
    args = parse_cli_args()
    target_slice = args.slice
    target_scenarios = parse_scenario_filter(args.scenarios)

    run_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")

    suffix = f"_{'_'.join(sorted(target_scenarios))}" if target_scenarios and len(target_scenarios) <= 5 else ""
    archive_dir = Path(f"archive_{target_slice}{suffix}_{run_timestamp}")

    scenarios = excel_io.load_scenarios(args.workbook)
    wb = openpyxl.load_workbook(args.workbook)
    ws_razm = wb["Разметка"]

    tasks = excel_io.get_pending_tasks(
        ws_razm=ws_razm,
        scenarios=scenarios,
        target_slice=target_slice,
        supported_platforms=set(scrapers.PLATFORM_HANDLERS.keys()),
        target_scenarios=target_scenarios,
    )

    filter_info = ", ".join(sorted(target_scenarios)) if target_scenarios else "ВСЕ"
    print(f"Срез: '{target_slice}' | Сценарии: [{filter_info}]")
    print(f"Найдено незаполненных задач (сценарий × площадка): {len(tasks)}")

    if args.dry_run:
        for (scenario, _, platform), rows in tasks.items():
            print(f"{scenario} | {platform} | позиций к сбору: {len(rows)}")
        wb.close()
        return

    if not tasks:
        print("Нет задач для выполнения (возможно, выбранные сценарии уже заполнены или отсутствуют в выбранном срезе).")
        return

    archive_dir.mkdir(parents=True)
    async with Stealth().use_async(async_playwright()) as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir="./browser_profile_spb",
            headless=False,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            geolocation={"latitude": 59.9343, "longitude": 30.3351},
            permissions=["geolocation"],
            viewport={"width": 1366, "height": 900},
        )
        page = await context.new_page()

        if args.pause:
            await page.goto("https://www.avito.ru/sankt-peterburg/predlozheniya_uslug",
                            wait_until="domcontentloaded", timeout=45000)
            input("После подготовки браузера нажмите Enter для запуска сбора ")

        for (scen_id, slice_name, platform), rows_info in tasks.items():
            scen = scenarios[scen_id]
            print(f"\n[{scen_id} | {platform}] Запрос: '{scen['query']}'")

            handler = scrapers.PLATFORM_HANDLERS[platform]
            try:
                card_urls = await handler(page, scen["query"])
            except Exception as e:
                print(f"  Ошибка поиска на {platform}: {e}")
                continue

            serp_id = f"{scen_id}_{slice_name}_{platform}_{run_timestamp}".replace(" ", "_")
            serp_height = PLATFORM_SERP_HEIGHTS.get(platform, 2000)
            serp_rel = await capturer.save_serp_screenshot(page, archive_dir, serp_id, viewport_height=serp_height)


            rows_info.sort(key=lambda x: x[2])

            for (row_idx, row_id, pos) in rows_info:
                if pos > len(card_urls):
                    continue

                card_url = card_urls[pos - 1]
                print(f"  Позиция {pos} ({row_id}): {card_url}")

                try:
                    card_paths = await capturer.capture_card_artifacts(page, archive_dir, card_url, row_id)
                    excel_io.write_card_row(ws_razm, row_idx, card_url, today_str, card_paths, serp_rel)
                except Exception as e:
                    print(f"  Ошибка обработки карточки {card_url}: {e}")

            wb.save(args.workbook)

        await context.close()

    cloud_url = uploader.zip_and_upload_to_yadisk(archive_dir, YD_TOKEN, YD_REMOTE_FOLDER)
    print(f"\nСбор завершён. Таблица обновлена: {args.workbook}")
    print(f"Ссылка на архив в Яндекс Диске: {cloud_url}")


if __name__ == "__main__":
    asyncio.run(main())
