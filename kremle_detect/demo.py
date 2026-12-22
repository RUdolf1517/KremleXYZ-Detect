# -*- coding: utf-8 -*-
"""
Демо-приложение: посмотреть kremle-detect вживую за одну команду.

    pip install "kremle-detect[demo]"
    kremle-detect serve
    # → http://localhost:8000

Что показывает:
    /         обычная страница (для не-Яндекс браузеров)
    /api/me   JSON-эндпоинт: сюда fetch-клиент получает 403 + captcha_required
    /stats    живая страница со счётчиками (/kremle/stats), автообновление
    /shadow   тот же сайт, но политика monitor: ничего не блокируется

Переменные окружения:
    KREMLE_DEMO_POLICY=monitor   — полный shadow-режим (ничего не блокировать)
    KREMLE_DEMO_PORT=8000
    KREMLE_REDIS_URL=redis://... — хранилище вместо MemoryStorage
    KREMLE_QUESTIONS_IMAGES=1    — показывать задания с рисунком
    KREMLE_DEMO_SAMPLE_IMAGE=1   — одно локальное задание с картинкой (без сети)
    KREMLE_DEMO_OVERLAY=1        — капча окном поверх страницы, а не отдельной
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Any, Optional


# Демо-задание с рисунком. Картинка — SVG прямо в data-URI: не требует сети,
# не зависит от «Решу ЕГЭ» и живёт ровно столько, сколько живёт этот файл.
_SAMPLE_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='180' height='180' "
    "viewBox='0 0 180 180'>"
    "<rect x='4' y='4' width='172' height='172' fill='#ffffff' "
    "stroke='#111111' stroke-width='2'/>"
    "<path d='M20 160 L160 160 L160 20 Z' fill='#cfe0ff' stroke='#111111' "
    "stroke-width='2'/>"
    "<path d='M20 160 L160 20' stroke='#111111' stroke-width='1' "
    "stroke-dasharray='5 5'/>"
    "</svg>"
)

SAMPLE_IMAGE_QUESTION = {
    'q': 'Квадрат со стороной 4 разделён диагональю. Найдите площадь '
         'закрашенной фигуры (рисунок в условии).',
    'opts': ['4', '8', '12', '16'],
    'ans': 1,
    'category': 'custom',
    'images': [{
        'url': 'data:image/svg+xml;charset=utf-8,'
               + urllib.parse.quote(_SAMPLE_SVG),
        'alt': 'квадрат, разделённый диагональю',
    }],
}


# FastAPI разбирает аннотации роутов по глобальным именам модуля, а не по
# локальным: тип `Request` кладём сюда при сборке демо с окном поверх страницы.
_DemoRequest: Any = None


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def build_app(policy: Optional[dict] = None,
              questions_images: Optional[bool] = None,
              sample_image: Optional[bool] = None,
              overlay: Optional[bool] = None):
    """
    Собирает демо-приложение FastAPI.

    Пример:
        app = build_app()                       # блокирующая политика
        app = build_app({'yandex_browser': 'monitor'})   # shadow
        app = build_app(questions_images=True)  # капча с рисунками
        app = build_app(sample_image=True)      # одно встроенное задание с SVG
        app = build_app(overlay=True)           # капча окном поверх страницы

    ``sample_image`` подмешивает задание с картинкой, нарисованной прямо в
    странице (data-URI SVG): капчу с рисунком можно посмотреть в любом браузере
    и без доступа к «Решу ЕГЭ».
    """
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, JSONResponse

    from .integrations.fastapi_ext import KremleFastAPI

    app = FastAPI(title='kremle-detect demo')

    storage = None
    redis_url = os.environ.get('KREMLE_REDIS_URL')
    if redis_url:
        from .storage import RedisStorage
        storage = RedisStorage(url=redis_url)

    if questions_images is None:
        questions_images = _env_flag('KREMLE_QUESTIONS_IMAGES')
    if sample_image is None:
        sample_image = _env_flag('KREMLE_DEMO_SAMPLE_IMAGE')
    if overlay is None:
        overlay = _env_flag('KREMLE_DEMO_OVERLAY')

    extra_questions = None
    only_extra = False
    question_count = 3
    max_errors = 1
    if sample_image:
        # Детерминированное демо: ровно одно задание, и оно с рисунком
        questions_images = True
        extra_questions = [dict(SAMPLE_IMAGE_QUESTION)]
        only_extra = True
        question_count = 1
        max_errors = 0

    kremle = KremleFastAPI(
        app,
        # пустая переменная окружения — это «не задано», а не «пустой ключ»
        secret=os.environ.get('KREMLE_SECRET') or 'demo-secret-not-for-production',
        storage=storage,
        categories=['math', 'physics'],
        question_count=question_count,
        max_errors=max_errors,
        extra_questions=extra_questions,
        only_extra=only_extra,
        policy=policy,
        verified_ttl=300,
        # демо не должно упираться в лимит выдачи при нагрузочном смоуке
        challenge_rate_limit=1000,
        rate_limit=1000 if _env_flag('KREMLE_DEMO_LOADTEST') else 10,
        questions_source=os.environ.get('KREMLE_QUESTIONS_SOURCE', 'auto'),
        mixed_ratio=float(os.environ.get('KREMLE_MIXED_RATIO', 0.5)),
        questions_images=questions_images,
        overlay=overlay,
        # демо-кнопки ставят долг сами — их гард пропускает
        skip_paths=['/docs', '/openapi.json', '/redoc', '/demo/pending'],
    )

    @app.get('/', response_class=HTMLResponse)
    async def index():
        return _index_html(overlay)

    # Демо-кнопка: без Яндекса и без правки заголовков поставить себе «долг
    # капчи» и увидеть настоящий путь «статус → окно → verify», а не картинку.
    from fastapi import Request
    from fastapi.responses import RedirectResponse

    from .session import mark_pending

    # FastAPI разбирает аннотации по глобальным именам модуля, а не по
    # локальным: без этого `request` стал бы обязательным query-параметром.
    global _DemoRequest
    _DemoRequest = Request

    @app.get('/demo/pending')
    async def demo_pending(request: _DemoRequest):
        mark_pending(request.session, 'yandex_referrer')
        return RedirectResponse('/', status_code=303)

    @app.get('/api/me')
    async def me():
        return JSONResponse({'ok': True, 'user': 'not-a-yandex-browser'})

    @app.get('/stats', response_class=HTMLResponse)
    async def stats_page():
        return _STATS_HTML

    app.state.kremle = kremle
    return app


def main(host: str = '0.0.0.0', port: Optional[int] = None,
         questions_images: Optional[bool] = None,
         sample_image: Optional[bool] = None,
         overlay: Optional[bool] = None) -> None:
    """Запуск демо через uvicorn (нужен ``kremle-detect[demo]``)."""
    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(
            'Для демо нужен uvicorn: pip install "kremle-detect[demo]"'
        ) from exc

    mode = os.environ.get('KREMLE_DEMO_POLICY', '').lower()
    policy = None
    if mode == 'monitor':
        policy = {
            'yandex_bot': 'monitor',
            'yandex_browser': 'monitor',
            'yandex_client_hints': 'monitor',
            'yandex_referrer': 'monitor',
        }

    # Телеметрия — по переменным окружения, без правок кода (см. telemetry.py)
    from .telemetry import configure_from_env

    telemetry = configure_from_env()

    app = build_app(policy, questions_images=questions_images,
                    sample_image=sample_image, overlay=overlay)
    engine = app.state.kremle.engine
    port = port or int(os.environ.get('KREMLE_DEMO_PORT', '8000'))

    banner = 'shadow (ничего не блокируется)' if policy else 'challenge (Яндекс — капча)'
    if app.state.kremle.overlay:
        banner += ', окно поверх страницы'
    print(f'kremle-detect demo → http://localhost:{port}  [{banner}]')
    if telemetry['tracing']:
        print('   трейсы: OTLP включён (kremle.challenge → kremle.verify)')
    if telemetry['json_logs']:
        print('   логи: JSON в stderr')
    if engine.questions_images:
        from .images import has_image, stats
        from .questions.sdamgia import read_cache

        cached_images = stats(engine.images_cache_dir)
        if cached_images['count']:
            print(f'   капча с рисунками: http://localhost:{port}/kremle/challenge '
                  f'({cached_images["count"]} рисунков в локальном кеше)')
        else:
            hotlinks = 0
            for cat in engine.categories:
                data = read_cache(cat)
                for question in (data or {}).get('questions') or []:
                    hotlinks += sum(1 for img in question.get('images') or []
                                    if isinstance(img, dict) and not has_image(img.get('url', '')))
            print(f'   капча с рисунками: http://localhost:{port}/kremle/challenge')
            if hotlinks:
                print(f'   рисунков в локальном кеше нет ({hotlinks} горячих ссылок) — '
                      'скачать: kremle-detect questions sync --images --download')
    else:
        print('   рисунки выключены: kremle-detect serve --images (или --sample-image)')
    uvicorn.run(app, host=host, port=port, log_level='info')


_OVERLAY_BLOCK = """  <div class="box box--flag">
    <p><b>Капча поверх страницы.</b> Нажмите кнопку — проверка откроется окном
       прямо над этим текстом, без перехода на отдельный адрес. Фон затемнится,
       страница останется на месте. В бою <code>Esc</code> окно не закрывает —
       «закрыть и зайти» это и есть обход; здесь Esc разрешён, чтобы вы
       не застряли в демо.</p>
    <p><button id="overlay-demo" type="button">Открыть капчу поверх страницы</button></p>
    <p class="muted">Это тот же виджет, что стоит на настоящем сайте:
       <code>KremleWidget.guardOverlay()</code>. Серверный режим включается
       флагом <code>--overlay</code> — тогда <code>/api/me</code> отдаёт
       <code>403</code>, пока проверка не пройдена, а страница вокруг открывается
       как обычно.</p>
    <p class="muted" id="overlay-state"><!-- OVERLAY-STATE --></p>
    <p><a href="/demo/pending">поставить «долг капчи» и вернуться сюда →</a></p>
  </div>
"""


_INDEX_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>kremle-detect demo</title>
<style>
  body { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
         background: #0a0a0a; color: #eee; margin: 0; padding: 3rem 1.5rem; }
  main { max-width: 720px; margin: 0 auto; }
  h1 { font-size: 1.5rem; letter-spacing: .05em; }
  a { color: #8ab4ff; }
  code { background: #171717; padding: .15rem .35rem; border-radius: 3px; }
  .box { border: 1px solid #2a2a2a; padding: 1rem 1.25rem; margin: 1.25rem 0; }
  .muted { color: #888; font-size: .9rem; }
  button { font: inherit; background: #171717; color: #eee;
           border: 1px solid #333; padding: .4rem .8rem; cursor: pointer; }
  pre { white-space: pre-wrap; word-break: break-word; color: #9ae6b4; }
  .box--flag { border-color: #0039a6; border-left-width: 4px; }
  #overlay-demo { background: #0039a6; border-color: #0039a6; color: #fff;
                  padding: .55rem 1.1rem; letter-spacing: .02em; }
  #overlay-demo:hover { background: #d52b1e; border-color: #d52b1e; }
  body::before { content: ""; position: fixed; top: 0; left: 0; right: 0;
                 height: 4px; z-index: 100; background: linear-gradient(
                   to bottom, #fff 0 33.33%, #0039a6 33.33% 66.66%,
                   #d52b1e 66.66% 100%); }
</style>
</head>
<body>
<main>
  <h1>[ kremle-detect demo ]</h1>
  <p class="muted">Фильтр по браузеру: Яндекс Браузер, Яндекс-боты и переходы
     с Яндекса получают капчу с вопросами ЕГЭ. Остальные проходят сразу.</p>

  <div class="box">
    <p><b>1. Проверить себя.</b> Откройте <a href="/api/me">/api/me</a> — это JSON-эндпоинт.
       Из Яндекс Браузера придёт <code>403 {"error": "captcha_required"}</code>,
       а не HTML-страница капчи.</p>
    <p><b>2. Посмотреть счётчики.</b> <a href="/stats">/stats</a> — живая страница
       над <code>/kremle/stats</code>.</p>
    <p><b>3. Сырой JSON.</b> <a href="/kremle/stats">/kremle/stats</a> ·
       <a href="/kremle/health">/kremle/health</a> ·
       <a href="/kremle/metrics">/kremle/metrics</a></p>
    <p><b>4. Посмотреть капчу.</b> <a href="/kremle/challenge">/kremle/challenge</a> —
       выдаётся любому браузеру, Яндекс для этого не нужен. Чтобы в заданиях были
       рисунки, запустите <code>kremle-detect serve --images</code>, а чтобы
       посмотреть на рисунок совсем без сети — <code>kremle-detect serve --sample-image</code>.</p>
  </div>

<!-- OVERLAY -->

  <div class="box">
    <p><b>Shadow-режим.</b> Перезапустите демо с
      <code>KREMLE_DEMO_POLICY=monitor kremle-detect serve</code> —
      ничего не блокируется, но всё считается (события <code>shadow</code>).</p>
    <p><b>Капча окном.</b> <code>KREMLE_DEMO_OVERLAY=1 kremle-detect serve</code> —
      вместо отдельной страницы проверка открывается поверх страницы.</p>
    <button id="ping">Сделать fetch на /api/me</button>
    <pre id="out">—</pre>
  </div>

  <p class="muted">Сгенерировано kremle-detect. Это демо, а не продакшн-конфиг:
     секрет задан в коде, хранилище — память процесса.</p>
</main>
<script src="/kremle/widget/kremle-widget.min.js"></script>
<script>
  var demoGuard = null;
  document.getElementById('overlay-demo').onclick = function () {
    // Окно без ожидания детекции: демо должно показывать форму проверки,
    // а не заставлять человека искать Яндекс Браузер.
    demoGuard = KremleWidget.guardOverlay({
      autoCheck: false,
      reloadOnPass: false,
      description: 'Демо: три задания из банка. На настоящем сайте Esc окно не ' +
                   'закрывает — закрыть его значило бы обойти проверку.',
    });
    demoGuard.open();
  };

  // Выход из демо-окна. В бою такого нет намеренно: «закрыть и зайти» — обход.
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && demoGuard) {
      demoGuard.close();
      demoGuard = null;
    }
  });

  document.getElementById('ping').onclick = async function () {
    var out = document.getElementById('out');
    try {
      var r = await fetch('/api/me', {headers: {'Accept': 'application/json'}});
      out.textContent = r.status + ' ' + JSON.stringify(await r.json());
    } catch (e) {
      out.textContent = 'ошибка: ' + e;
    }
  };
</script>
</body>
</html>
"""


def _index_html(overlay: bool = False) -> str:
    """Страница демо; блок «капча поверх страницы» есть всегда."""
    page = _INDEX_HTML.replace('<!-- OVERLAY -->', _OVERLAY_BLOCK)
    state = (
        'сервер в режиме окна: включён'
        if overlay else
        'сервер в режиме окна выключен (kremle-detect serve --overlay)'
    )
    return page.replace('<!-- OVERLAY-STATE -->', state)


_STATS_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>kremle-detect — статистика</title>
<style>
  body { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
         background: #0a0a0a; color: #eee; margin: 0; padding: 3rem 1.5rem; }
  main { max-width: 760px; margin: 0 auto; }
  h1 { font-size: 1.25rem; letter-spacing: .05em; }
  table { border-collapse: collapse; width: 100%; margin: 1rem 0; }
  td { border-bottom: 1px solid #1e1e1e; padding: .35rem .5rem; }
  td:last-child { text-align: right; color: #9ae6b4; }
  .muted { color: #888; font-size: .85rem; }
  a { color: #8ab4ff; }
</style>
</head>
<body>
<main>
  <h1>[ kremle-detect — статистика ]</h1>
  <p class="muted">Обновляется каждые 3 секунды. Это тот же JSON, что отдаёт
     <a href="/kremle/stats">/kremle/stats</a>.</p>
  <table id="t"></table>
  <p class="muted" id="ts"></p>
</main>
<script>
function row(label, value) {
  var tr = document.createElement('tr');
  var a = document.createElement('td');
  a.textContent = label;
  var b = document.createElement('td');
  b.textContent = value;
  tr.appendChild(a); tr.appendChild(b);
  return tr;
}
function flat(prefix, obj, acc) {
  Object.keys(obj).forEach(function (k) {
    var v = obj[k];
    var name = prefix ? prefix + '.' + k : k;
    if (v && typeof v === 'object') { flat(name, v, acc); }
    else { acc.push([name, v]); }
  });
  return acc;
}
async function refresh() {
  try {
    var r = await fetch('/kremle/stats', {headers: {'Accept': 'application/json'}});
    if (r.status === 401) {
      /* Опс-роуты закрыты токеном: страница не притворяется, что данных нет,
         а говорит, что именно случилось и где взять цифры. */
      document.getElementById('t').innerHTML = '';
      document.getElementById('ts').textContent =
        'опс-роуты закрыты: нужен Authorization: Bearer <ops_token> ' +
        '(curl -H "Authorization: Bearer $KREMLE_OPS_TOKEN" /kremle/stats)';
      return;
    }
    var data = await r.json();
    var table = document.getElementById('t');
    table.innerHTML = '';
    flat('', data, []).forEach(function (pair) {
      table.appendChild(row(pair[0], String(pair[1])));
    });
    document.getElementById('ts').textContent =
      'обновлено: ' + new Date().toLocaleTimeString();
  } catch (e) {
    document.getElementById('ts').textContent = 'ошибка: ' + e;
  }
}
refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>
"""
