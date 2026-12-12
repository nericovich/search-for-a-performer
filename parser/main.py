import os
import re
import json
import uuid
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
api_mod = importlib.import_module("api_client")

load_dotenv()

EXCEL_PATH = os.getenv("EXCEL_FILE", "Качество поиска — Санкт-Петербург.xlsx")
DEFAULT_SLICE = os.getenv("TARGET_SLICE", "Первый")
DEFAULT_SCENARIOS = os.getenv("TARGET_SCENARIOS", "")

SEARCH_API_BASE = os.getenv("SEARCH_API_BASE", "https://kazeev.ru/search-api")
SEARCH_API_TOKEN = os.getenv("SEARCH_API_TOKEN", "")

PROGRESS_FILE = Path("progress_state.json")

PLATFORM_SERP_HEIGHTS = {
    "Яндекс Исполнители": 2300,
    "Профи.ру": 6000,
    "Авито Услуги": 2200,
}


def make_task_key(slice_name: str, scen_id: str, platform: str) -> str:
    return f"{slice_name.strip()}|{scen_id.strip().upper()}|{platform.strip()}"


def load_progress() -> set[str]:
    if not PROGRESS_FILE.exists():
        return set()
    try:
        data = json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
        return set(data.get("completed", []))
    except Exception:
        return set()


def save_progress(completed_set: set[str]) -> None:
    tmp_file = PROGRESS_FILE.with_suffix(".tmp")
    tmp_file.write_text(
        json.dumps({"completed": sorted(completed_set)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_file.replace(PROGRESS_FILE)


def mark_completed(slice_name: str, scen_id: str, platform: str, completed_set: set[str]) -> None:
    completed_set.add(make_task_key(slice_name, scen_id, platform))
    save_progress(completed_set)


def parse_scenario_filter(raw_items: list[str] | None) -> set[str] | None:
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
    parser = argparse.ArgumentParser(description="Парсер карточек исполнителей с отправкой в Search API")
    parser.add_argument("--slice", "-s", default=DEFAULT_SLICE, choices=["Первый", "Повторный"])
    parser.add_argument(
        "--scenarios",
        "-g",
        nargs="+",
        default=[DEFAULT_SCENARIOS] if DEFAULT_SCENARIOS else None,
    )
    parser.add_argument(
        "--reset-progress",
        action="store_true",
        help="Сбросить локальный файл прогресса progress_state.json",
    )
    return parser.parse_args()


async def main():
    if not SEARCH_API_TOKEN:
        raise RuntimeError("Не задан SEARCH_API_TOKEN в .env")

    api = api_mod.SearchApiClient(SEARCH_API_BASE, SEARCH_API_TOKEN)
    me = api.check_auth()
    print(f"API подключен. Пользователь: {me.get('username')} | Роль: {me.get('role')}")

    args = parse_cli_args()
    target_slice = args.slice
    target_scenarios = parse_scenario_filter(args.scenarios)

    if args.reset_progress and PROGRESS_FILE.exists():
        PROGRESS_FILE.unlink()
        print("[Прогресс] Файл progress_state.json удалён.")

    completed_tasks = load_progress()
    if completed_tasks:
        print(f"[Прогресс] Загружено выполненных шагов: {len(completed_tasks)}")

    batch_id = str(uuid.uuid4())
    run_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")

    suffix = f"_{'_'.join(sorted(target_scenarios))}" if target_scenarios and len(target_scenarios) <= 5 else ""
    archive_dir = Path(f"archive_{target_slice}{suffix}_{run_timestamp}")
    archive_dir.mkdir(parents=True, exist_ok=True)

    scenarios = excel_io.load_scenarios(EXCEL_PATH)
    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws_razm = wb["Разметка"]

    tasks = excel_io.get_pending_tasks_from_scenarios(
        ws_razm=ws_razm,
        scenarios=scenarios,
        target_slice=target_slice,
        supported_platforms=set(scrapers.PLATFORM_HANDLERS.keys()),
        target_scenarios=target_scenarios,
    )

    if not tasks:
        print("Нет задач для выполнения.")
        return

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

        try:
            await page.goto("https://www.avito.ru/sankt-peterburg/predlozheniya_uslug", wait_until="domcontentloaded", timeout=45000)
            await asyncio.to_thread(input, "Пройдите капчу при необходимости и нажмите Enter для старта...")

            for (scen_id, slice_name, platform), rows_info in tasks.items():
                task_key = make_task_key(slice_name, scen_id, platform)
                if task_key in completed_tasks:
                    print(f"[{scen_id} | {platform}] Уже выполнено ранее (progress_state.json) — пропускаем.")
                    continue

                scen = scenarios[scen_id]
                capture_id = str(uuid.uuid4())
                collected_at = datetime.datetime.now().astimezone().isoformat()
                print(f"\n[{scen_id} | {platform}] Запрос: '{scen['query']}' (capture_id={capture_id})")

                handler = scrapers.PLATFORM_HANDLERS[platform]
                try:
                    serp_data = await handler(page, scen["query"])
                except Exception as e:
                    print(f"  Ошибка парсинга выдачи: {e}")
                    try:
                        api.send_capture({
                            "batch_id": batch_id,
                            "capture_id": capture_id,
                            "scenario": scen_id,
                            "scenario_version": 1,
                            "platform": platform,
                            "slice": slice_name,
                            "collected_at": collected_at,
                            "entered_query": scen["query"],
                            "city": "Санкт-Петербург",
                            "filters": {},
                            "url": "",
                            "status": "load_error",
                            "results": [],
                            "organic_top5": [{"position": i, "state": "unknown"} for i in range(1, 6)],
                        })
                    except Exception as api_err:
                        raise RuntimeError(f"Критическая ошибка API при отправке load_error ({scen_id} | {platform}): {api_err}") from api_err
                    continue

                items = serp_data.get("items", [])

                if "авито" in platform.lower() and not items:
                    print(f"  [Ошибка] С платформы '{platform}' не получено ни одной карточки для '{scen['query']}' (вероятна капча или блокировка). В прогресс не добавляем.")
                    continue

                serp_id = f"{scen_id}_{slice_name}_{platform}_{run_timestamp}".replace(" ", "_")
                serp_height = PLATFORM_SERP_HEIGHTS.get(platform, 2000)
                serp_rel = await capturer.save_serp_screenshot(page, archive_dir, serp_id, viewport_height=serp_height)
                serp_png_path = archive_dir / serp_rel

                api_results = []
                captured_photos = {}
                ad_comments = {}

                for item in items:
                    pos = item["position"]
                    card_url = item["url"]
                    is_ad = item["is_ad"]
                    comment = item.get("comment")

                    if is_ad and comment:
                        ad_comments[pos] = comment

                    file_prefix = f"{scen_id}_{slice_name}_{platform}_pos{pos}".replace(" ", "_")
                    print(f"  Позиция {pos} [{'РЕКЛАМА: ' + comment if is_ad else 'ОРГАНИКА'}]: {card_url}")

                    result_entry = {
                        "position": pos,
                        "url": card_url,
                        "is_ad": is_ad,
                    }

                    try:
                        artifacts = await capturer.capture_card_artifacts(page, archive_dir, card_url, file_prefix)
                        result_entry["card"] = {
                            "provider_id": item["provider_id"],
                            "html": artifacts["html"],
                            "json_text": artifacts["json_text"],
                        }
                        captured_photos[pos] = (archive_dir / artifacts["png_rel"], card_url)
                    except Exception as e:
                        print(f"    Ошибка открытия карточки {card_url}: {e}")

                    api_results.append(result_entry)

                organic_positions = [r["position"] for r in api_results if not r["is_ad"]]
                organic_top5 = []
                for org_idx in range(1, 6):
                    if org_idx <= len(organic_positions):
                        organic_top5.append({
                            "position": org_idx,
                            "state": "filled",
                            "result_position": organic_positions[org_idx - 1],
                        })
                    else:
                        state = "empty" if len(api_results) == 0 else "unknown"
                        organic_top5.append({"position": org_idx, "state": state})

                capture_payload = {
                    "batch_id": batch_id,
                    "capture_id": capture_id,
                    "scenario": scen_id,
                    "scenario_version": 1,
                    "platform": platform,
                    "slice": slice_name,
                    "collected_at": collected_at,
                    "entered_query": scen["query"],
                    "city": "Санкт-Петербург",
                    "filters": {},
                    "url": serp_data["serp_url"],
                    "status": "ok" if api_results else "empty",
                    "serp_html": serp_data["serp_html"],
                    "results": api_results,
                    "organic_top5": organic_top5,
                }

                try:
                    resp_data = api.send_capture(capture_payload)
                    run_id = resp_data.get("run_id")
                    print(f"  [API] Прогон сохранён (run_id={run_id})")

                    # Загрузка общего скриншота выдачи (поисковая строка + 5 карточек)
                    if run_id and serp_png_path.exists():
                        api.upload_serp_screenshot(run_id, serp_png_path)
                        print(f"    [API] Общий скриншот выдачи загружен для {run_id}")

                    for res_row in resp_data.get("results", []):
                        pos = res_row["position"]
                        api_row_id = res_row["row_id"]

                        if res_row.get("snapshot_id") and pos in captured_photos:
                            png_path, src_url = captured_photos[pos]
                            api.upload_card_photo(api_row_id, png_path, src_url)
                            print(f"    [API] Фото загружено для {api_row_id} (pos={pos})")

                        if pos in ad_comments:
                            api.publish_note(api_row_id, ad_comments[pos])
                            print(f"    [API] Опубликована пометка '{ad_comments[pos]}' для {api_row_id}")

                except Exception as e:
                    raise RuntimeError(f"Критическая ошибка API ({scen_id} | {platform}): {e}") from e

                organic_items = [i for i in items if not i["is_ad"]]
                rows_info.sort(key=lambda x: x[2])
                for (row_idx, row_id, org_pos) in rows_info:
                    if row_idx is None or org_pos > len(organic_items):
                        continue
                    org_item = organic_items[org_pos - 1]
                    prefix = f"{scen_id}_{slice_name}_{platform}_pos{org_item['position']}".replace(" ", "_")
                    paths_str = f"cards/{prefix}.png | cards/{prefix}.html | cards/{prefix}.json"
                    excel_io.write_card_row(ws_razm, row_idx, org_item["url"], today_str, paths_str, serp_rel)

                wb.save(EXCEL_PATH)
                mark_completed(slice_name, scen_id, platform, completed_tasks)

        finally:
            await context.close()


if __name__ == "__main__":
    asyncio.run(main())