"""Запускаем примеры из Markdown, чтобы документация не расходилась с API."""

import logging
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[1] / 'docs'


def example(page, marker, **context):
    text = (DOCS / page).read_text(encoding='utf-8')
    blocks = re.findall(r'^```python\n(.*?)^```', text, re.M | re.S)
    code, = [block for block in blocks if marker in block]
    context['__name__'] = __name__
    exec(compile(code, page, 'exec'), context)
    return context


@pytest.mark.parametrize('page', ['integrations/flask.md', 'operations.md'])
def test_on_detect_example(page, monkeypatch, caplog):
    pytest.importorskip('flask')
    monkeypatch.setenv('KREMLE_SECRET', 'example-test')
    app = example(page, 'def on_detect(')['app']
    app.testing = True
    app.add_url_rule('/example', 'example', lambda: 'ok')
    with caplog.at_level(logging.INFO):
        response = app.test_client().get('/example', headers={'User-Agent': 'YaBrowser/24.1'})
    assert response.status_code == 302
    assert 'Сигнал yandex_browser от 127.0.0.1 на /example' in caplog.text


@pytest.mark.parametrize('page', ['integrations/fastapi.md', 'operations.md'])
def test_fastapi_storage_example(page, monkeypatch):
    pytest.importorskip('fastapi')
    fakeredis = pytest.importorskip('fakeredis')
    monkeypatch.setenv('KREMLE_SECRET', 'example-test')
    monkeypatch.setattr('redis.from_url', lambda url: fakeredis.FakeRedis())
    env = example(page, 'storage=storage, async_offload=True')
    store = env['kremle'].engine.storage
    assert store is env['storage']
    store.set('example', {'ok': True}, ttl=60)
    assert store.get('example') == {'ok': True}


def test_async_examples(monkeypatch):
    fake = pytest.importorskip('fakeredis.aioredis')
    monkeypatch.setattr('redis.asyncio.from_url', lambda *a, **kw: fake.FakeRedis())
    example('operations.md', 'storage = AsyncRedisStorage(')
    example('operations.md', 'storage = AsyncStorageAdapter(')


def test_bare_core_example():
    page = 'integrations/bare-core.md'
    ctx = example(page, 'result = detect(')
    assert ctx['result'].browser and ctx['result'].referrer
    missing = ctx['detect']({})
    assert not missing and missing.reason is None
    ctx = example(page, 'engine = CaptchaEngine(')
    ctx = example(page, 'html = render_captcha_html(', **ctx)
    assert ctx['challenge'].token in ctx['html']
    example(page, 'verification = engine.verify(', **ctx)
