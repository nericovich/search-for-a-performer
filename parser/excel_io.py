import openpyxl


def load_scenarios(excel_path: str) -> dict:
    """Читает лист 'Сценарии' и возвращает словарь запросов по их ID."""
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    ws_scen = wb["Сценарии"]
    scenarios = {}
    for row in ws_scen.iter_rows(min_row=7, values_only=True):
        scen_id = row[0]
        if not scen_id:
            continue
        scenarios[scen_id] = {
            "id": scen_id,
            "query": row[4],
            "condition": row[6] or "Без условия",
        }
    return scenarios


def get_pending_tasks(
    ws_razm,
    scenarios: dict,
    target_slice: str,
    supported_platforms: set,
    target_scenarios: set | None = None,
) -> dict:
    """Группирует незаполненные строки листа 'Разметка' с учётом среза и списка ID сценариев."""
    tasks = {}
    for row_idx in range(11, ws_razm.max_row + 1):
        row_id = ws_razm.cell(row_idx, 1).value
        scen_id = ws_razm.cell(row_idx, 2).value
        slice_name = ws_razm.cell(row_idx, 3).value
        platform = ws_razm.cell(row_idx, 4).value
        pos = ws_razm.cell(row_idx, 5).value
        existing_url = ws_razm.cell(row_idx, 6).value

        if not row_id or slice_name != target_slice or existing_url:
            continue
        if target_scenarios and scen_id not in target_scenarios:
            continue
        if scen_id not in scenarios or platform not in supported_platforms:
            continue

        key = (scen_id, slice_name, platform)
        tasks.setdefault(key, []).append((row_idx, row_id, pos))
    return tasks


def write_card_row(ws_razm, row_idx: int, card_url: str, date_str: str, card_paths: str, serp_path: str) -> None:
    """Точечно заполняет технические ячейки строки, не затрагивая формулы и оценки."""
    ws_razm.cell(row_idx, 6).value = card_url    # F: URL карточки
    ws_razm.cell(row_idx, 7).value = date_str    # G: Дата сбора
    ws_razm.cell(row_idx, 19).value = card_paths # S: Снимок карточки
    ws_razm.cell(row_idx, 20).value = serp_path  # T: Снимок выдачи / ID сбора