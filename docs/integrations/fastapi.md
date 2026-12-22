# FastAPI

> «Скорость — это тоже дисциплина: быстро ответил — значит, не подвёл.»

FastAPI стоит на Starlette, поэтому рядом живут две родственные интеграции —
[Starlette](starlette.md) (то же ядро без FastAPI) и [Litestar](litestar.md)
(тот же протокол на другом фреймворке).

## Минимум

```python
from fastapi import FastAPI
from kremle_detect.integrations.fastapi_ext import KremleFastAPI

app = FastAPI()

kremle = KremleFastAPI(
    app,
    categories=['math', 'physics'],
    question_count=10,
    secret='your-secret',
)

@app.get('/')
async def index():
    return {'message': 'Добро пожаловать!'}
```

`SessionMiddleware` добавляется автоматически, если её ещё нет (нужна для куки
капчи). Если у вас уже своя — библиотека её не трогает.

Между прочим, движок синхронный — и это не отсталость, а основательность:
HMAC считается предсказуемо, кеш вопросов читается честно, никакой гонки.

## Долг капчи и адаптивность

Параметры конструктора те же, что у Flask: `sticky_referrer=True` (по
умолчанию) держит требование капчи в сессии, пока её не пройдут, —
`sticky_ttl=900` задаёт окно. `adaptive=True`, `adaptive_threshold=3`,
`adaptive_extra_questions=2` ужесточают капчу после серии провалов с одного IP.

`overlay=True` — капча окном поверх страницы: переход по ссылке проходит,
`fetch` и API по-прежнему получают `403`. Нужен виджет или `<KremleOverlay>`;
подробности — [Капча поверх страницы](../overlay.md).

## Заголовки безопасности и CSP

Роуты капчи отвечают с `X-Frame-Options: DENY`, `X-Content-Type-Options:
nosniff`, `Referrer-Policy: no-referrer` и CSP. Политика настраивается:

```python
KremleFastAPI(app, csp_policy='')                    # не отправлять CSP
KremleFastAPI(app, csp_policy="default-src 'self'")  # своя политика
```

Разбор политики по умолчанию и последствий ужесточения —
[Безопасность: CSP](../security.md#csp-как-ужесточить-и-что-сломается).

## Ротация секрета

```python
KremleFastAPI(app, secret=['новый-ключ', 'старый-ключ'])
```

Первый ключ подписывает, все проверяют: капчи, выданные до смены, доживают свой
TTL. Дефолтный `kremle-default-secret` пишет WARNING в лог при старте.

## Асинхронность и event loop

Движок работает с синхронным хранилищем. В FastAPI передайте ему
`RedisStorage` и оставьте `async_offload=True` (по умолчанию), чтобы
операции выполнялись в пуле потоков. Задайте `KREMLE_SECRET` в окружении.

```python
import os
from fastapi import FastAPI
from kremle_detect.integrations.fastapi_ext import KremleFastAPI
from kremle_detect.storage import RedisStorage

app = FastAPI()
storage = RedisStorage(url='redis://localhost:6379/0')
kremle = KremleFastAPI(app, storage=storage, async_offload=True,
                       secret=os.environ['KREMLE_SECRET'])
```

Для самостоятельного асинхронного кода можно использовать `AsyncRedisStorage`
или обернуть синхронное хранилище в `AsyncStorageAdapter`.
[Примеры записи и чтения](../operations.md#async).

## Headless / JSON

Если весь сервис — API, HTML-капча бессмысленна:

```python
KremleFastAPI(app, headless=True)
```

`GET /kremle/challenge` отдаёт JSON вместо страницы. Подробнее —
[SPA и JSON](spa.md).

## Middleware без привязки к app

```python
from kremle_detect.integrations.fastapi_ext import KremleFastAPI

kremle = KremleFastAPI()          # без app
...
kremle.init_app(app)              # в lifespan / create_app
```

## OpenAPI

Роуты капчи попадают в схему как обычные эндпоинты. Чтобы они не мозолили
глаза в публичной документации API:

```python
KremleFastAPI(app, enable_ops_routes=False)
```

Это выключит только health/stats/metrics — ручки капчи остаются, они нужны
людям.

## Проверка

```bash
uvicorn myapp:app --reload
curl -H 'User-Agent: Mozilla/5.0 ... YaBrowser/24.1 ...' localhost:8000/
curl -H 'User-Agent: Mozilla/5.0 ... Chrome/120.0 ...' localhost:8000/
```

Первая команда должна вернуть `403` с `challenge_url`, вторая — `200`.

---

*Дисклеймер: патриотический пафос на этой странице — сатира в жанре
государственнического текста, а не политическая позиция проекта и не
рекомендация блокировать чьи-либо браузеры. Технические утверждения — правда,
их проверяют тесты; идеологические — шутка.*
