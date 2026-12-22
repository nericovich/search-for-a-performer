# База данных и API истории парсинга

**Внешний адрес API** — [https://kazeev.ru/search-api](https://kazeev.ru/search-api/health). PostgreSQL и API работают на домашнем ноутбуке в Docker Compose-проекте `search-quality-storage`. PostgreSQL доступен внутри Docker-сети, а локальный API слушает `127.0.0.1:18765`. Внешний HTTPS обслуживает Caddy на `vpn-ru`, который передаёт запросы на ноутбук через выделенный SSH-туннель поверх WireGuard.

## Доступ для участников

API читает архив `S001–S024`, принимает новые результаты парсинга и поддерживает исправление, публикацию и загрузку фото. Роли, маршруты и примеры запросов собраны в [инструкции участника](PARTICIPANTS.md). Для `/health` токен не требуется. Остальные маршруты принимают заголовок `Authorization: Bearer <API_TOKEN>`.

```sh
BASE=https://kazeev.ru/search-api
curl -fsS "$BASE/health"

# Введите токен без отображения на экране.
read -rs API_TOKEN
printf '\n'
curl -fsS -H "Authorization: Bearer $API_TOKEN" "$BASE/v1/inventory"
curl -fsS -H "Authorization: Bearer $API_TOKEN" "$BASE/v1/cards/S019-1-1-4"
```

| Запрос | Результат |
|---|---|
| `GET /health` | Проверка работы API и БД |
| `GET /v1/inventory` | Контрольные количества записей и файлов |
| `GET /v1/captures?scenario=S019&limit=100&offset=0` | Попытки сбора. Фильтр по сценарию необязательный. Размер страницы от 1 до 500. |
| `POST /v1/captures` | Запись одной попытки, выдачи, карточек и исходных документов с токеном `publisher`. Повтор с тем же ID идемпотентен. |
| `GET /v1/captures/{run_id}` | Сведения о попытке, показы, органический топ‑5, документы и скриншоты выдачи. |
| `POST /v1/captures/{run_id}/screenshot` | Загрузка общего скриншота выдачи с токеном `publisher`. Повтор того же файла к тому же прогону возвращает прежний ID. |
| `PUT /v1/captures/{run_id}/normalizations/{version}` | Запись версии нормализации выдачи в PostgreSQL с токеном `publisher`. |
| `GET /v1/captures/{run_id}/normalizations` | Список сохранённых версий с указанием автора и времени загрузки. |
| `GET /v1/captures/{run_id}/normalizations/{version}` | JSON конкретной версии нормализации. |
| `GET /v1/cards/{row_id}` | Карточка, запрос, условие, позиции и идентификаторы документов и изображений. Архивный ID берётся из Excel, новый возвращается при записи попытки. |
| `GET /v1/documents/{id}` | Исходный документ. `parser_json` содержит `extracted_text`. HTML возвращается как обычный текст. |
| `GET /v1/media/{id}` | JSON с подписанной ссылкой на файл в Object Storage. Ссылка действует 300 секунд и открывается без токена API. |
| `POST /v1/cards/{row_id}/photos` | Загрузка файла к существующему снимку карточки с токеном `publisher` |

Новые фотографии карточек сохраняются под префиксом `performer-search/photos/`, общие скриншоты выдачи — под `performer-search/serp/`. PostgreSQL хранит ссылку на объект, связь с карточкой или прогоном и логин загрузившего. Архивные скриншоты хранятся под префиксом `performer-search/history/`.

Чтобы получить текст карточки для локальной обработки, возьмите идентификатор документа из ответа о карточке. В примере используется `jq`.

```sh
document_id=$(
  curl -fsS -H "Authorization: Bearer $API_TOKEN" "$BASE/v1/cards/S019-1-1-4" |
    jq -er '.documents[] | select(.kind == "parser_json") | .id'
)
curl -fsS -H "Authorization: Bearer $API_TOKEN" "$BASE/v1/documents/$document_id" |
  jq -r '.extracted_text'
```

`401` означает отсутствующий или неверный токен, `404` — неизвестный идентификатор, `409` по маршруту медиа — загрузка файла ещё не подтверждена. В исторических данных плановую позицию из Excel хранит `planned_position`. Фактические позиции и признаки рекламы могут быть неизвестны.

## Обслуживание на ноутбуке

```sh
ssh home
cd ~/search-quality-storage
docker compose ps
curl -fsS http://127.0.0.1:18765/health
```

Для доступа с Mac в обход внешнего маршрута используйте `ssh -N -L 18765:127.0.0.1:18765 home`. На шлюзе состояние туннеля проверяется командой `systemctl status search-quality-forward`. Файлы туннеля и маршрута находятся в [gateway/](gateway/).

Для повторного развёртывания поместите рядом с `compose.yaml` файл `.env` с разными `POSTGRES_PASSWORD` и `API_TOKEN`. Для доступа к бакету `prod-m3107` нужен S3-профиль `[default]` в `secrets/credentials`. Затем выполните `docker compose up -d --wait --build`. Схема из [schema.sql](schema.sql) автоматически применяется к новому тому PostgreSQL.

### Токены участников

Выдавайте по одному персональному токену на участника или локальный воркер. Роль `publisher` включает публикацию и загрузку фото. Роль `editor` позволяет работать с черновиками, а `reader` подходит для чтения. Старый токен из `.env` сохраняет доступ на чтение.

```sh
docker compose exec -T api python manage_tokens.py issue --subject participant-login --role publisher
docker compose exec -T api python manage_tokens.py list
docker compose exec -T api python manage_tokens.py revoke UUID-ТОКЕНА
```

Команда выдачи показывает токен один раз. Передайте его владельцу по закрытому каналу. Список токенов выводит идентификаторы, владельцев, роли и дату отзыва. В PostgreSQL хранится хеш токена.

Первоначально выданные токены хранятся на ноутбуке в закрытом каталоге `~/.config/search-quality/participant-tokens/`. Например, файл одного участника можно открыть в своём терминале командой `ssh home 'cat ~/.config/search-quality/participant-tokens/sasha.json'`.

Для существующего тома PostgreSQL перед запуском новой версии API примените миграции по порядку в одной транзакции.

```sh
cat migrations/*.sql | docker compose exec -T db psql -v ON_ERROR_STOP=1 --single-transaction \
  -U search_quality -d search_quality
docker compose up -d --wait --build --no-deps api
```

### Импорт истории

Положите рабочую книгу и ZIP в `imports/`. Команда также читает распакованные каталоги `imports/cards/` и `imports/serp/`.

```sh
docker compose exec -T api python import_history.py /imports/history.xlsx /imports --upload-media
```

Повторная загрузка тех же файлов сохраняет прежнее число записей. При догрузке архивов сверяйте итог `475` карточек с URL, `5` незаполненных исторических строк и `pending_assets`. Для импорта без отправки PNG в S3 опустите `--upload-media`.

### Чтение БД и резервная копия

Выполняйте команды на ноутбуке из `~/search-quality-storage`.

```sh
docker compose exec -T db psql -U search_quality -d search_quality -c \
  "SELECT kind, count(*) FROM raw_documents GROUP BY kind ORDER BY kind;"

umask 077
docker compose exec -T db pg_dump -Fc -U search_quality -d search_quality \
  > "search-quality-$(date +%F).dump"
```

Сценарии, партии и попытки связаны через `scenarios`, `crawl_batches`, `crawl_jobs` и `search_runs`. Показ хранится в `search_results`, его документы — в `raw_documents`, ссылки на изображения — в `media_assets`. Дамп содержит данные PostgreSQL и ссылки на файлы. Сами изображения хранятся в `prod-m3107`.

## Проверка на чистой базе

Из корня проекта выполните `bash storage/verify-compose.sh`. Нужны Docker Compose с поддержкой `--wait` и Python 3. Скрипт создаёт временный проект с PostgreSQL 16, отдельным томом и динамическим портом на localhost. Он проверяет запуск API, пустой инвентарь и требование авторизации для нормализаций. При выходе скрипт удаляет тестовые контейнеры, том и локальный образ API. Файлы `.env`, `imports/` и `secrets/` рабочего сервиса в тест не копируются.

Для проверки записи используйте отдельную тестовую PostgreSQL 16 с пользователем `search_quality` и правом создавать схемы. Установите зависимости из `requirements-check.txt` и задайте `POSTGRES_PASSWORD` для этой базы. Имя базы по умолчанию — `search_quality`, его можно изменить через `POSTGRES_DB`.

```sh
POSTGRES_HOST=127.0.0.1 python3 storage/test_api.py
```

Тест создаёт уникальную схему, дважды применяет миграции и проверяет загрузку выдачи, чтение и запись нормализаций, повторные запросы, конфликты версий и права. Загрузка скриншота использует имитацию S3. После проверки временная схема удаляется.
