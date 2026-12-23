# Публикация нормализации через API

Для локального сервера задайте `SEARCH_API_BASE=http://127.0.0.1:18765` и используйте тестовые токены. По умолчанию адаптер обращается к `https://kazeev.ru/search-api`.

Из корня репозитория, при заданных API_TOKEN (чтение) и PUBLISHER_TOKEN (роль publisher), задайте META как путь к каталогу markup.csv и scenarios.csv, RUN как путь к новому каталогу.

```sh
cmake -S card_normalization -B build/cards
cmake --build build/cards
python3 card_normalization/read_s019.py --publish build/cards/normalize_cards "$META" "$RUN"
```

Без флага --publish запуск заканчивается локальными JSONL. Адаптер выбирает единственный исторический run_id для S019, Яндекс Исполнителей и первого среза с S019-1-1-4. Он сверяет документы с контрольной суммой API, когда она есть. Для публикации нужны HTML и parser_json всех сохранённых карточек и целевая запись в итоговом файле. PNG в этом режиме не запрашивается. Временный каталог запуска содержит исходные ответы, журнал и read_summary.json для диагностики.

## Где проходит граница между загрузкой и обработкой

Оба режима используют один порядок действий.

1. `capture_api.download_capture` проверяет ID выдачи, карточки и снимка, сохраняет исходные документы и сверяет SHA-256, если сервер передал контрольную сумму. Для повторных показов одной карточки достаточно одной загрузки.
2. `local_capture.prepare_local` работает с сохранёнными файлами без сетевых запросов. Она готовит каталог `archive/cards/`, журнал и CSV. `local_capture.finish` запускает C++ и проверяет комплектность трёх отчётов. Для повторных показов ранг привязан к фактической позиции.
3. `capture_api.publish` принимает только готовый пакет и проверяет результат записи повторным чтением. Неполный комплект документов останавливает обработку до отправки.

## Все выдачи из API

```sh
python3 card_normalization/normalize_all.py build/cards/normalize_cards "$META" "$RUN"
```

Для пакетного запуска задайте переменную окружения `PUBLISHER_TOKEN` с правами чтения исходников и публикации версий. Используйте новый каталог `RUN` для полного повторного расчёта после изменения кода или исходных данных.

Пакетный запуск читает список попыток с пагинацией и проверяет запись каждой версии повторным GET. Для карточек парсера сохраняется серверный `row_id`. Если у карточки нет плановой позиции, `planned_position` остаётся `null`. Фактические позиции и органические места берутся из выдачи. Пустая выдача тоже сохраняется с её статусом.

В `manifest.jsonl` записываются `run_id`, версия и число карточек, а при сбое ещё и причина. Повторный запуск с тем же каталогом продолжает обработку с выдач без подтверждённой версии.

## Состав версии

* cards.jsonl содержит row_id, url, collected_at, extracted_text, json_path, html_path, png_path, scenario_id, slice, platform, planned_position, planned_query, query_type, target, condition, name, description, yandex_service_catalog, profile_id, listing_id, listing_title, listing_unavailability_reason, seller_id, seller_name, position_in_results, is_ad, source_search_term, source_search_term_matches_plan, search_impressions.
* search_results.jsonl содержит collection_id (run_id), scenario_id, platform, slice, status, collected_at, planned_query, entered_query, displayed_query, city, filters, serp_url, screenshot_path, end_of_results, impressions, ads, organic_top5, source_organic_top5, top5_state. Исходные пять слотов API сохраняются с position, state, row_id, result_position. Они доступны в source_organic_top5 для сверки. Для расчётов используется organic_top5. У Авито адаптер сопоставляет объявление с блоком в HTML выдачи по ID. Пометка «Продвинуто» даёт is_ad = null. Если такой показ прерывает подтверждённый порядок, последующие органические места остаются unknown. Отсутствующая карточка даёт null в нормализованной ссылке. Позиция из плана не используется для вычисления фактического ранга.
* missing_first_slice.jsonl содержит поля строки markup.csv (row_id, scenario_id, slice, platform, planned_position) и reason. Область отчёта API ограничена сценарием, площадкой и срезом запуска. Пустые файлы представлены пустыми массивами.

Вложенные объекты, порядок строк в каждом файле, типы и null сохраняются. Передаётся JSON-содержимое строк. Пробелы и порядок ключей не входят в сравнение. Снимки экрана, тело HTML и служебные журналы не входят в три отчёта.

## Как участнику 5 прочитать результат

Клиент обращается к API проекта по HTTPS. Для записи он выполняет
`PUT /v1/captures/{run_id}/normalizations/{version}` с ролью publisher.
Версия — SHA-256 от канонического JSON всего пакета в UTF-8.
Для каждого успешно обработанного запуска точная пара `run_id` и `version`
записывается в `manifest.jsonl`. После PUT клиент читает пакет по тому же
пути и проверяет его содержимое целиком.

Участник 5 может использовать эту пару для
`GET /v1/captures/{run_id}/normalizations/{version}` с токеном чтения.
Массивы записей находятся в `reports["cards.jsonl"]`,
`reports["search_results.jsonl"]` и `reports["missing_first_slice.jsonl"]`.
Список версий выдачи доступен по `GET /v1/captures/{run_id}/normalizations`.
Для анализа органической выдачи берите `organic_top5`. Поле
`source_organic_top5` сохраняет исходные данные для сверки.

## Проверки

```sh
python3 card_normalization/test_acceptance.py build/cards/normalize_cards
python3 card_normalization/test_read_s019.py build/cards/normalize_cards "$ARCHIVE" "$META" "$REFERENCE/cards.jsonl" "$FIXTURE"
```

Задайте ARCHIVE как каталог распакованной поставки с карточками первого среза S019,
REFERENCE как каталог проверенного архивного отчёта с каталогом услуг Яндекса
и FIXTURE как новый путь. Контрольный прогон использует локальные документы.
