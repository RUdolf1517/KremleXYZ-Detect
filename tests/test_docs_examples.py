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
