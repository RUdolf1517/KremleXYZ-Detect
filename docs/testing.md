# Тесты

> «Что не проверено — того не существует. Что проверено наполовину — существует
> наполовину, а падает целиком.»

```bash
python -m pip install -e ".[all,test]"
# Быстрый прогон без живого Redis
python -m pytest tests/ -q -rs -m "not redis"
# Полный прогон CI на Python 3.12 с отдельной тестовой базой Redis
export KREMLE_TEST_REDIS_URL=redis://localhost:6379/15
python -m pytest tests/ -q -rs --cov=kremle_detect --cov-report=json --cov-fail-under=85
python scripts/coverage_gate.py
```

Покрыто: детекция, ядро капчи, валидация настроек, одноразовые токены, rate limit,
резолвинг IP, политика сегментов и `sample_rate`, метрики и health, TTL «пройдено»,
провайдер «Решу ЕГЭ» (разбор HTML, дистракторы, кеш, fallback), Flask/Django/FastAPI
(JSON-гард и разбор `Accept`, monitor, ops-роуты, logout), `AsyncRedisStorage` /
`AsyncStorageAdapter` на фейковом клиенте и CLI вопросов. Количество пройденных и пропущенных тестов смотрите
в [журнале CI для нужного коммита](https://github.com/RUdolf1517/KremleXYZ-Detect/actions/workflows/ci.yml).
Первый порог pytest-cov составляет 85 %. Затем скрипт читает свежий
`coverage.json` и требует 90 % в целом и 95–100 % для отдельных модулей
по настройкам `[tool.kremle.coverage]` в `pyproject.toml`.

```bash
(cd kremle-react && npm ci && npm test && npm run typecheck && npm run build)
(cd kremle-widget && npm ci && npm test && npm run build)
ruff check .                                                        # линтер
mypy kremle_detect                                                   # типы
```

## Отдельные наборы

```bash
# живой Redis (нужен docker run -p 6379:6379 redis:7)
KREMLE_TEST_REDIS_URL=redis://localhost:6379/15 pytest -m redis

# без Docker: in-memory двойник с поддержкой Lua (pip install "fakeredis[lua]")
KREMLE_TEST_REDIS_FAKE=1 pytest -m redis

# e2e на настоящем HTTP-сервере (uvicorn в потоке, реальные куки)
pytest tests/test_e2e.py

# Для локального замера демо повышает лимит неудачных ответов до 1000.
KREMLE_DEMO_LOADTEST=1 kremle-detect serve &
python scripts/loadtest.py -n 300 -c 20

# то же, но на настоящем Redis: хранилище задаётся у сервера, не у скрипта
KREMLE_DEMO_LOADTEST=1 KREMLE_REDIS_URL=redis://localhost:6379/0 kremle-detect serve --port 8001 &
python scripts/loadtest.py --url http://127.0.0.1:8001 --label redis
```

В JSON поле `statuses` содержит коды HTTP, а `outcomes` разделяет сетевые ошибки,
неожиданные статусы, ограничения и оценённые попытки (`evaluated`).
Для сценария `yandex` ожидается 403. Ошибки дают ненулевой код выхода.
Задержки и RPS учитывают все попытки, поэтому проверяйте число ошибок.

## Что гоняет CI

Python 3.9–3.13 с сервисом Redis (и **падает**, если Redis-тесты молча
скипнулись), оба этапа проверки покрытия, `mypy` на всей
библиотеке, сборку wheel с проверкой содержимого, `pip-audit`/`npm audit`, тесты
и сборку React-пакета, `mkdocs build --strict`, а также неблокирующий
нагрузочный смоук в двух прогонах — на памяти и на настоящем Redis
(числа обоих — в summary PR, чтобы видеть цену сети в хранилище).
Отдельные workflow: публикация по тегу `v*` (PyPI + npm) и ежедневная проверка
живого портала «Решу ЕГЭ».

## Правила для новых тестов

- Тест не ходит в сеть: `get=` подменяется, портал — фикстурами, Redis — `fakeredis`.
- Тест воспроизводит баг **до** фикса и проходит после — иначе это не тест, а
  декорация.
- Тест, который «иногда падает», равен отсутствию теста: флаки лечатся, а не
  перезапускаются.
- Покрытие меряется по модулям, а не только суммарно: `scripts/coverage_gate.py`
  знает пороги из `pyproject.toml` и называет просевший файл по имени.
- Инструменты тоже тестируются: `tests/test_coverage_gate.py` проверяет сам гейт,
  иначе он рискует быть «всегда зелёным».

---

*Дисклеймер: патриотический пафос на этой странице — сатира в жанре
государственнического текста, а не политическая позиция проекта и не
рекомендация блокировать чьи-либо браузеры. Технические утверждения — правда,
их проверяют тесты; идеологические — шутка.*
