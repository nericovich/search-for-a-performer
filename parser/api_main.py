import argparse
import asyncio
import datetime
import importlib
import json
import logging
import os
import re
import traceback
import uuid
from capture_outbox import PendingCapture
from pathlib import Path
from typing import Any

import openpyxl
from dotenv import load_dotenv
from playwright.async_api import Page, async_playwright
from playwright_stealth import Stealth

excel_io = importlib.import_module("excel_io")
scrapers = importlib.import_module("api_platform_scrapers")
capturer = importlib.import_module("artifact_capturer")
api_mod = importlib.import_module("api_client")

load_dotenv()

EXCEL_PATH = os.getenv("EXCEL_FILE", "Качество поиска — Санкт-Петербург.xlsx")
DEFAULT_SLICE = os.getenv("TARGET_SLICE", "Первый")
DEFAULT_SCENARIOS = os.getenv("TARGET_SCENARIOS", "")

SEARCH_API_BASE = os.getenv("SEARCH_API_BASE", "https://kazeev.ru/search-api")
SEARCH_API_TOKEN = os.getenv("SEARCH_API_TOKEN", "")

PROGRESS_FILE = Path("progress_state.json")
FAILED_FILE = Path("failed_tasks.json")
ERROR_LOG_FILE = Path("parser_errors.log")

PLATFORM_SERP_HEIGHTS = {
    "Яндекс Исполнители": 2300,
    "Профи.ру": 6000,
    "Авито Услуги": 2200,
}


def setup_error_logger() -> logging.Logger:
    logger = logging.getLogger("parser_errors")
    logger.setLevel(logging.ERROR)
    logger.propagate = False

    if not logger.handlers:
        handler = logging.FileHandler(ERROR_LOG_FILE, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    return logger


error_logger = logging.getLogger("parser_errors")


def log_exception(
    context_label: str,
    exc: BaseException | str,
    url: str = "",
    extra: dict[str, Any] | None = None,
) -> str:
    """Пишет подробную запись об ошибке со стектрейсом в parser_errors.log."""
    err_msg = str(exc)
    tb = traceback.format_exc() if isinstance(exc, BaseException) else ""
    details = [f"Контекст: {context_label}", f"Ошибка: {err_msg}"]
    if url:
        details.append(f"URL: {url}")
    if extra:
        details.append(f"Детали: {json.dumps(extra, ensure_ascii=False)}")
    if tb and tb.strip() != "NoneType: None":
        details.append(f"Traceback:\n{tb.strip()}")

    error_logger.error("\n".join(details) + "\n" + "-" * 80)
    return err_msg


def make_task_key(slice_name: str, scen_id: str, platform: str) -> str:
    return f"{slice_name.strip()}|{scen_id.strip().upper()}|{platform.strip()}"


def load_progress() -> set[str]:
    if not PROGRESS_FILE.exists():
        return set()
    try:
        data = json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
        return set(data.get("completed", []))
    except Exception as exc:
        log_exception("Чтение progress_state.json", exc)
        return set()


def save_progress(completed_set: set[str]) -> None:
    tmp_file = PROGRESS_FILE.with_suffix(".tmp")
    tmp_file.write_text(
        json.dumps({"completed": sorted(completed_set)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_file.replace(PROGRESS_FILE)


def mark_completed(slice_name: str, scen_id: str, platform: str, completed_set: set[str]) -> None:
    task_key = make_task_key(slice_name, scen_id, platform)
    completed_set.add(task_key)
    save_progress(completed_set)
    remove_failed_record(task_key)


def record_failed_task(
    task_key: str,
    query: str,
    error_type: str,
    error_msg: str,
    current_url: str = "",
) -> None:
    """Сохраняет метаданные сбоя в failed_tasks.json с накоплением истории попыток."""
    records: dict[str, Any] = {}
    if FAILED_FILE.exists():
        try:
            records = json.loads(FAILED_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            log_exception("Чтение failed_tasks.json", exc)
            records = {}

    prev = records.get(task_key, {})
    attempts = int(prev.get("attempts", 0)) + 1

    records[task_key] = {
        "query": query,
        "error_type": error_type,
        "error": error_msg,
        "url": current_url,
        "attempts": attempts,
        "failed_at": datetime.datetime.now().astimezone().isoformat(),
    }

    tmp_file = FAILED_FILE.with_suffix(".tmp")
    tmp_file.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_file.replace(FAILED_FILE)


def remove_failed_record(task_key: str) -> None:
    if not FAILED_FILE.exists():
        return
    try:
        records = json.loads(FAILED_FILE.read_text(encoding="utf-8"))
        if task_key in records:
            del records[task_key]
            tmp_file = FAILED_FILE.with_suffix(".tmp")
            tmp_file.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_file.replace(FAILED_FILE)
    except Exception as exc:
        log_exception(f"Удаление {task_key} из failed_tasks.json", exc)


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
        "--pause",
        action="store_true",
        help="Открыть Авито перед стартом и дождаться нажатия Enter (для ручного прохождения капчи)",
    )
    parser.add_argument(
        "--reset-progress",
        action="store_true",
        help="Сбросить локальные файлы прогресса и ошибок",
    )
    parser.add_argument("--workbook", type=Path, default=Path(EXCEL_PATH))
    parser.add_argument("--dry-run", action="store_true", help="Показать план без браузера и API")
    return parser.parse_args()


def build_organic_top5(api_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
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
    return organic_top5


async def save_error_artifacts(page: Page, archive_dir: Path, prefix: str) -> None:
    """Сохраняет скриншот и HTML страницы в момент ошибки для последующего разбора."""
    err_dir = archive_dir / "errors"
    err_dir.mkdir(parents=True, exist_ok=True)
    try:
        await page.screenshot(path=str(err_dir / f"{prefix}.png"), full_page=False)
    except Exception as exc:
        log_exception(f"Скриншот ошибки {prefix}", exc)

    try:
        html = await page.content()
        (err_dir / f"{prefix}.html").write_text(html, encoding="utf-8")
    except Exception as exc:
        log_exception(f"Дамп HTML ошибки {prefix}", exc)


async def collect_serp_and_cards(
    page: Page,
    archive_dir: Path,
    scen_id: str,
    slice_name: str,
    platform: str,
    query: str,
    capture_id: str,
    run_timestamp: str,
) -> dict[str, Any] | None:
    """Этап 1: сбор выдачи, скриншота SERP и артефактов отдельных карточек."""
    task_key = make_task_key(slice_name, scen_id, platform)
    handler = scrapers.PLATFORM_HANDLERS[platform]

    try:
        serp_data = await handler(page, query)
    except Exception as exc:
        current_url = page.url
        err_prefix = f"{scen_id}_{slice_name}_{platform}_{run_timestamp}".replace(" ", "_")
        error_text = log_exception(
            f"Парсинг выдачи [{task_key}]",
            exc,
            url=current_url,
            extra={"query": query, "capture_id": capture_id},
        )
        print(f"  [Ошибка парсинга] {error_text} (детали в {ERROR_LOG_FILE})")

        await save_error_artifacts(page, archive_dir, err_prefix)
        record_failed_task(task_key, query, type(exc).__name__, error_text, current_url)
        return {"status": "load_error", "url": current_url}

    items = serp_data.get("items", [])

    # Авито при капче возвращает пустой список без исключения — фиксируем как ошибку
    if "авито" in platform.lower() and not items:
        current_url = serp_data.get("serp_url", page.url)
        msg = f"С платформы '{platform}' не получено ни одной карточки (вероятна капча)"
        err_prefix = f"{scen_id}_{slice_name}_{platform}_empty_{run_timestamp}".replace(" ", "_")
        log_exception(
            f"Пустая выдача Авито [{task_key}]",
            msg,
            url=current_url,
            extra={"query": query, "capture_id": capture_id},
        )
        print(f"  [Ошибка] {msg}. В прогресс не добавляем.")
        await save_error_artifacts(page, archive_dir, err_prefix)
        record_failed_task(task_key, query, "EmptyAvitoSerp", msg, current_url)
        return None

    serp_id = f"{scen_id}_{slice_name}_{platform}_{run_timestamp}".replace(" ", "_")
    serp_height = PLATFORM_SERP_HEIGHTS.get(platform, 2000)
    serp_rel = await capturer.save_serp_screenshot(
        page, archive_dir, serp_id, viewport_height=serp_height
    )
    serp_png_path = archive_dir / serp_rel

    card_artifacts: dict[int, dict[str, Any]] = {}
    for item in items:
        pos = item["position"]
        card_url = item["url"]
        is_ad = item["is_ad"]
        comment = item.get("comment")

        file_prefix = f"{scen_id}_{slice_name}_{platform}_pos{pos}".replace(" ", "_")
        label = f"РЕКЛАМА: {comment}" if is_ad else "ОРГАНИКА"
        print(f"  Позиция {pos} [{label}]: {card_url}")

        try:
            artifacts = await capturer.capture_card_artifacts(
                page, archive_dir, card_url, file_prefix
            )
            card_artifacts[pos] = artifacts
        except Exception as card_err:
            log_exception(
                f"Открытие карточки [{task_key} | pos={pos}]",
                card_err,
                url=card_url,
                extra={"query": query, "capture_id": capture_id},
            )
            print(f"    Ошибка открытия карточки {card_url}: {card_err} (записано в {ERROR_LOG_FILE})")

    return {
        "status": "ok",
        "serp_url": serp_data["serp_url"],
        "serp_html": serp_data["serp_html"],
        "serp_rel": serp_rel,
        "serp_png_path": serp_png_path,
        "items": items,
        "card_artifacts": card_artifacts,
    }


def evaluate_and_submit_results(
    api: Any,
    ws_razm: Any,
    wb: Any,
    archive_dir: Path,
    batch_id: str,
    capture_id: str,
    collected_at: str,
    scen_id: str,
    slice_name: str,
    platform: str,
    query: str,
    today_str: str,
    rows_info: list[tuple[int | None, str, int]],
    collected_data: dict[str, Any],
) -> None:
    """Этап 2: подсчёт позиций/метрик, отправка в Search API и запись в Excel."""
    task_key = make_task_key(slice_name, scen_id, platform)

    if collected_data["status"] == "load_error":
        current_url = collected_data["url"]
        try:
            api.send_capture({
                "batch_id": batch_id,
                "capture_id": capture_id,
                "scenario": scen_id,
                "scenario_version": 1,
                "platform": platform,
                "slice": slice_name,
                "collected_at": collected_at,
                "entered_query": query,
                "city": "Санкт-Петербург",
                "filters": {},
                "url": current_url,
                "status": "load_error",
                "results": [],
                "organic_top5": [{"position": i, "state": "unknown"} for i in range(1, 6)],
            })
        except Exception as api_err:
            log_exception(
                f"Отправка load_error в API [{task_key}]",
                api_err,
                url=current_url,
                extra={"capture_id": capture_id},
            )
            raise RuntimeError(
                f"Критическая ошибка API при отправке load_error ({scen_id} | {platform}): {api_err}"
            ) from api_err
        return

    items = collected_data["items"]
    card_artifacts = collected_data["card_artifacts"]
    serp_png_path: Path = collected_data["serp_png_path"]
    serp_rel: str = collected_data["serp_rel"]

    api_results: list[dict[str, Any]] = []
    captured_photos: dict[int, tuple[Path, str]] = {}
    ad_comments: dict[int, str] = {}

    for item in items:
        pos = item["position"]
        card_url = item["url"]
        is_ad = item["is_ad"]
        comment = item.get("comment")

        if is_ad and comment:
            ad_comments[pos] = comment

        result_entry: dict[str, Any] = {
            "position": pos,
            "url": card_url,
            "is_ad": is_ad,
        }

        if pos in card_artifacts:
            artifacts = card_artifacts[pos]
            result_entry["card"] = {
                "provider_id": item["provider_id"] or None,
                "html": artifacts["html"],
                "json_text": artifacts["json_text"],
            }
            captured_photos[pos] = (archive_dir / artifacts["png_rel"], card_url)

        api_results.append(result_entry)

    capture_payload = {
        "batch_id": batch_id,
        "capture_id": capture_id,
        "scenario": scen_id,
        "scenario_version": 1,
        "platform": platform,
        "slice": slice_name,
        "collected_at": collected_at,
        "entered_query": query,
        "city": "Санкт-Петербург",
        "filters": {},
        "url": collected_data["serp_url"],
        "status": "ok" if api_results else "empty",
        "serp_html": collected_data["serp_html"],
        "results": api_results,
        "organic_top5": build_organic_top5(api_results),
    }

    try:
        resp_data = api.send_capture(capture_payload)
        run_id = resp_data.get("run_id")
        print(f"  [API] Прогон сохранён (run_id={run_id})")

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

    except Exception as api_err:
        log_exception(
            f"Отправка результатов в Search API [{task_key}]",
            api_err,
            url=collected_data.get("serp_url", ""),
            extra={"capture_id": capture_id},
        )
        raise RuntimeError(f"Критическая ошибка API ({scen_id} | {platform}): {api_err}") from api_err

    organic_items = [i for i in items if not i["is_ad"]]
    rows_info.sort(key=lambda x: x[2])
    for row_idx, row_id, org_pos in rows_info:
        if row_idx is None or org_pos > len(organic_items):
            continue
        org_item = organic_items[org_pos - 1]
        paths_str = card_artifacts.get(org_item["position"], {}).get("paths_str", "")
        excel_io.write_card_row(ws_razm, row_idx, org_item["url"], today_str, paths_str, serp_rel)

    wb.save(EXCEL_PATH)


async def main() -> None:
    global EXCEL_PATH, error_logger
    args = parse_cli_args()
    EXCEL_PATH = str(args.workbook.resolve())
    if args.dry_run:
        scenarios = excel_io.load_scenarios(EXCEL_PATH)
        wb = openpyxl.load_workbook(EXCEL_PATH)
        try:
            tasks = excel_io.get_pending_tasks_from_scenarios(
                wb["Разметка"], scenarios, args.slice, set(scrapers.PLATFORM_HANDLERS),
                parse_scenario_filter(args.scenarios))
            for (scenario, _, platform), rows in sorted(tasks.items()):
                print(f"{scenario} | {platform} | позиций: {len(rows)}")
        finally:
            wb.close()
        return
    error_logger = setup_error_logger()
    if not SEARCH_API_TOKEN:
        exc = RuntimeError("Не задан SEARCH_API_TOKEN в .env")
        log_exception("Инициализация конфигурации", exc)
        raise exc

    api = api_mod.SearchApiClient(SEARCH_API_BASE, SEARCH_API_TOKEN)
    try:
        me = api.check_auth()
    except Exception as exc:
        log_exception("Проверка авторизации Search API", exc)
        raise

    print(f"API подключен. Пользователь: {me.get('username')} | Роль: {me.get('role')}")

    target_slice = args.slice
    target_scenarios = parse_scenario_filter(args.scenarios)

    if args.reset_progress:
        for state_file in (PROGRESS_FILE, FAILED_FILE):
            if state_file.exists():
                state_file.unlink()
        print("[Прогресс] Локальные файлы состояния удалены.")

    completed_tasks = load_progress()
    if completed_tasks:
        print(f"[Прогресс] Загружено выполненных шагов: {len(completed_tasks)}")

    batch_id = str(uuid.uuid4())
    run_timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")

    suffix = (
        f"_{'_'.join(sorted(target_scenarios))}"
        if target_scenarios and len(target_scenarios) <= 5
        else ""
    )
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
            if args.pause:
                await page.goto(
                    "https://www.avito.ru/sankt-peterburg/predlozheniya_uslug",
                    wait_until="domcontentloaded",
                    timeout=45000,
                )
                await asyncio.to_thread(
                    input, "После подготовки браузера нажмите Enter для запуска сбора "
                )

            for (scen_id, slice_name, platform), rows_info in tasks.items():
                task_key = make_task_key(slice_name, scen_id, platform)
                if task_key in completed_tasks:
                    print(f"[{scen_id} | {platform}] Уже выполнено ранее — пропускаем.")
                    continue

                scen = scenarios[scen_id]
                query = scen["query"]
                pending = PendingCapture.for_task(Path(EXCEL_PATH), task_key)
                saved = pending.load()
                if saved is not None:
                    print(f"[{scen_id} | {platform}] Повтор сохранённой отправки")
                    capture_id = saved["capture_id"]
                    collected_at = saved["collected_at"]
                    task_batch_id = saved["batch_id"]
                    task_archive_dir = Path(saved["archive_dir"])
                    task_today = saved["today_str"]
                    collected_data = saved["collected_data"]
                    if "serp_png_path" in collected_data:
                        collected_data["serp_png_path"] = Path(collected_data["serp_png_path"])
                    if "card_artifacts" in collected_data:
                        collected_data["card_artifacts"] = {int(k): v for k, v in collected_data["card_artifacts"].items()}
                else:
                    capture_id = str(uuid.uuid4())
                    collected_at = datetime.datetime.now().astimezone().isoformat()
                    task_batch_id = batch_id
                    task_archive_dir = archive_dir.resolve()
                    task_today = today_str
                if saved is None:
                    print(f"\n[{scen_id} | {platform}] Запрос: '{query}' (capture_id={capture_id})")

                    collected_data = await collect_serp_and_cards(
                        page=page,
                        archive_dir=task_archive_dir,
                        scen_id=scen_id,
                        slice_name=slice_name,
                        platform=platform,
                        query=query,
                        capture_id=capture_id,
                        run_timestamp=run_timestamp,
                    )

                    if collected_data is None:
                        continue

                    pending.save({"capture_id": capture_id, "collected_at": collected_at,
                                  "batch_id": task_batch_id, "archive_dir": str(task_archive_dir),
                                  "today_str": task_today, "query": query, "collected_data": collected_data})
                elif saved["query"] != query:
                    raise RuntimeError("Запрос изменился: сохранённая попытка требует проверки")

                evaluate_and_submit_results(
                    api=api,
                    ws_razm=ws_razm,
                    wb=wb,
                    archive_dir=task_archive_dir,
                    batch_id=task_batch_id,
                    capture_id=capture_id,
                    collected_at=collected_at,
                    scen_id=scen_id,
                    slice_name=slice_name,
                    platform=platform,
                    query=query,
                    today_str=task_today,
                    rows_info=rows_info,
                    collected_data=collected_data,
                )

                if collected_data["status"] == "ok":
                    mark_completed(slice_name, scen_id, platform, completed_tasks)
                pending.clear()

        except Exception as fatal_err:
            log_exception("Необработанное исключение в основном цикле main()", fatal_err, url=page.url)
            raise
        finally:
            await context.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nОстановлено пользователем.")
    except Exception as top_err:
        log_exception("Фатальное завершение скрипта", top_err)
        raise
