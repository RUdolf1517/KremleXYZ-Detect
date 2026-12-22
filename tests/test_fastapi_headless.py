# -*- coding: utf-8 -*-
"""
Тесты FastAPI headless-режима.

Проверяем, что при headless=True:
- middleware возвращает JSON 403 (не редирект) при детекции Яндекс-браузера
- GET /kremle/challenge возвращает JSON с вопросами (не HTML)
- POST /kremle/verify возвращает JSON с passed/errors/total
- обычный (не-Яндекс) запрос проходит насквозь

При headless=False (по умолчанию) — прежнее поведение с редиректом.
"""

import pytest

# Skip the entire module if fastapi is not installed (optional dependency)
pytest.importorskip('fastapi', reason='fastapi not installed')
pytest.importorskip('httpx', reason='httpx not installed (required by TestClient)')

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from kremle_detect.integrations.fastapi_ext import KremleFastAPI  # noqa: E402
from kremle_detect.storage import MemoryStorage  # noqa: E402

YANDEX_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) YaBrowser/24.1 Yowser/2.5 Safari/537.36'
NORMAL_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36'


def make_app(headless: bool = True) -> FastAPI:
    app = FastAPI()
    storage = MemoryStorage()
    KremleFastAPI(
        app,
        secret='test-secret',
        storage=storage,
        headless=headless,
        question_count=3,
        max_errors=1,
    )

    @app.get('/protected')
    async def protected():
        return {'ok': True}

    return app


def make_client(app, peer: str = '127.0.0.1', **kwargs) -> TestClient:
    """TestClient с управляемым адресом peer (для проверок IP-логики)."""
    try:
        return TestClient(app, client=(peer, 50000), **kwargs)
    except TypeError:  # старый Starlette без параметра client
        pytest.skip('Starlette без параметра client')


# ── Headless=True ─────────────────────────────────────────────────────────────

class TestHeadlessMiddleware:
    def setup_method(self):
        self.client = TestClient(make_app(headless=True), raise_server_exceptions=True)

    def test_yandex_browser_gets_json_403(self):
        """Яндекс-браузер → 403 JSON, не редирект."""
        r = self.client.get('/protected', headers={'User-Agent': YANDEX_UA}, follow_redirects=False)
        assert r.status_code == 403
        body = r.json()
        assert body['error'] == 'captcha_required'
        assert 'challenge_url' in body

    def test_yandex_referer_gets_json_403(self):
        """Реферер с Яндекса → 403 JSON."""
        r = self.client.get(
            '/protected',
            headers={'User-Agent': NORMAL_UA, 'Referer': 'https://yandex.ru/search?q=test'},
            follow_redirects=False,
        )
        assert r.status_code == 403
        body = r.json()
        assert body['error'] == 'captcha_required'

    def test_normal_user_passes_through(self):
        """Обычный пользователь проходит без капчи."""
        r = self.client.get('/protected', headers={'User-Agent': NORMAL_UA})
        assert r.status_code == 200
        assert r.json() == {'ok': True}

    def test_kremle_paths_not_intercepted(self):
        """/kremle/* не перехватывается middleware."""
        r = self.client.get('/kremle/challenge', headers={'User-Agent': YANDEX_UA})
        # Роут существует, middleware его пропускает — должен вернуть данные (не 403)
        assert r.status_code != 403

    def test_blacklisted_ip_gets_json_403(self):
        """Забаненный IP → 403 JSON с reason blacklisted."""
        storage = MemoryStorage()
        storage.blacklist_add('10.0.0.99', ttl=3600)

        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage, headless=True, question_count=3, max_errors=1)

        @app.get('/protected')
        async def protected():
            return {'ok': True}

        client = make_client(app, peer='10.0.0.99')
        r = client.get('/protected', headers={'User-Agent': NORMAL_UA})
        assert r.status_code == 403
        body = r.json()
        # забаненный IP получает отказ сразу, капча ему не предлагается
        assert body['error'] == 'blocked'
        assert body['reason'] == 'blacklisted'

    def test_spoofed_xff_does_not_bypass_detection(self):
        """X-Forwarded-For от недоверенного peer игнорируется."""
        storage = MemoryStorage()
        storage.blacklist_add('10.0.0.99', ttl=3600)
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage, headless=True,
                      question_count=3, max_errors=1)

        @app.get('/protected')
        async def protected():
            return {'ok': True}

        client = make_client(app, peer='203.0.113.5')
        r = client.get('/protected', headers={'User-Agent': NORMAL_UA, 'X-Forwarded-For': '10.0.0.99'})
        assert r.status_code == 200

    def test_xff_from_loopback_trusted_by_default(self):
        """Без trusted_proxies loopback — доверенный прокси (nginx на хосте)."""
        storage = MemoryStorage()
        storage.blacklist_add('10.0.0.99', ttl=3600)
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage, headless=True,
                      question_count=3, max_errors=1)

        @app.get('/protected')
        async def protected():
            return {'ok': True}

        client = make_client(app, peer='127.0.0.1')
        r = client.get('/protected', headers={'User-Agent': NORMAL_UA, 'X-Forwarded-For': '10.0.0.99'})
        assert r.status_code == 403
        assert r.json()['reason'] == 'blacklisted'

    def test_xff_honored_from_trusted_proxy(self):
        storage = MemoryStorage()
        storage.blacklist_add('10.0.0.99', ttl=3600)
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage, headless=True,
                      question_count=3, max_errors=1, trusted_proxies=['127.0.0.1'])

        @app.get('/protected')
        async def protected():
            return {'ok': True}

        client = make_client(app, peer='127.0.0.1')
        r = client.get('/protected', headers={'User-Agent': NORMAL_UA, 'X-Forwarded-For': '10.0.0.99'})
        assert r.status_code == 403
        assert r.json()['reason'] == 'blacklisted'


class TestHeadlessChallenge:
    def setup_method(self):
        self.client = TestClient(make_app(headless=True), raise_server_exceptions=True)

    def test_challenge_returns_json(self):
        """GET /kremle/challenge в headless режиме → JSON."""
        r = self.client.get('/kremle/challenge')
        assert r.status_code == 200
        assert r.headers['content-type'].startswith('application/json')
        body = r.json()
        assert 'questions' in body
        assert 'token' in body
        assert 'verify_url' in body
        assert isinstance(body['questions'], list)
        assert len(body['questions']) == 3

    def test_challenge_questions_have_no_answers(self):
        """Вопросы в challenge не содержат правильных ответов."""
        r = self.client.get('/kremle/challenge')
        for q in r.json()['questions']:
            assert 'ans' not in q
            assert 'q' in q
            assert 'opts' in q
            assert len(q['opts']) >= 2

    def test_verify_correct_answers(self):
        """Верные ответы → passed: true."""
        # Сначала создаём challenge через engine напрямую, чтобы знать ответы.
        # В headless-режиме клиент получает вопросы из /kremle/challenge
        # и отправляет ответы. Эмулируем полный flow.
        storage = MemoryStorage()
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage,
                      headless=True, question_count=3, max_errors=0)
        client = TestClient(app)

        # Получаем challenge
        r = client.get('/kremle/challenge')
        assert r.status_code == 200
        data = r.json()
        token = data['token']

        # Правильные ответы — берём из storage (engine создал challenge с ответами)
        # challenge хранится в storage под ключом challenge:{token}
        ch_data = storage.get(f'challenge:{token}')
        assert ch_data is not None
        answers = {str(i): q['ans'] for i, q in enumerate(ch_data['questions'])}

        r2 = client.post('/kremle/verify', json={'token': token, 'answers': answers})
        assert r2.status_code == 200
        result = r2.json()
        assert result['passed'] is True
        assert result['errors'] == 0

    def test_verify_wrong_answers(self):
        """Неверные ответы → passed: false."""
        storage = MemoryStorage()
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage,
                      headless=True, question_count=3, max_errors=0)
        client = TestClient(app)

        r = client.get('/kremle/challenge')
        token = r.json()['token']
        answers = {str(i): 99 for i in range(3)}

        r2 = client.post('/kremle/verify', json={'token': token, 'answers': answers})
        result = r2.json()
        assert result['passed'] is False
        assert result['errors'] == 3

    def test_status_endpoint(self):
        """GET /kremle/status → JSON с полем verified."""
        r = self.client.get('/kremle/status')
        assert r.status_code == 200
        body = r.json()
        assert 'verified' in body
        assert body['verified'] is False

    def test_challenge_not_cacheable(self):
        r = self.client.get('/kremle/challenge')
        assert 'no-store' in r.headers.get('cache-control', '')

    def test_verify_rate_limit(self):
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', headless=True, question_count=3,
                      max_errors=0, rate_limit=1, rate_window=37)
        client = make_client(app)

        def submit():
            token = client.get('/kremle/challenge').json()['token']
            return client.post('/kremle/verify', json={'token': token, 'answers': {'0': 99}})

        wrong = submit()
        assert wrong.status_code == 200
        assert 'Retry-After' not in wrong.headers
        limited = submit()
        assert limited.status_code == 429
        assert limited.headers['Retry-After'] == '37'
        assert 'no-store' in limited.headers['Cache-Control']
        assert limited.json() == {
            'passed': False, 'errors': -1, 'total': 0, 'error': 'rate_limited', 'redirect': None,
        }

    def test_challenge_rate_limit(self):
        storage = MemoryStorage()
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage, headless=True,
                      question_count=3, max_errors=1, challenge_rate_limit=1)
        client = make_client(app)
        assert client.get('/kremle/challenge').status_code == 200
        limited = client.get('/kremle/challenge')
        assert limited.status_code == 429
        assert limited.headers['retry-after'] == '600'

    def test_token_is_single_use(self):
        storage = MemoryStorage()
        app = FastAPI()
        KremleFastAPI(app, secret='test-secret', storage=storage, headless=True,
                      question_count=3, max_errors=0)
        client = make_client(app)
        token = client.get('/kremle/challenge').json()['token']
        answers = {str(i): q['ans'] for i, q in enumerate(storage.get(f'challenge:{token}')['questions'])}

        assert client.post('/kremle/verify', json={'token': token, 'answers': answers}).json()['passed']
        second = client.post('/kremle/verify', json={'token': token, 'answers': answers}).json()
        assert second['passed'] is False
        assert second['error'] == 'invalid_token'

    def test_broken_json_returns_400(self):
        r = self.client.post('/kremle/verify', content=b'not json',
                             headers={'Content-Type': 'application/json'})
        assert r.status_code == 400
        assert r.json()['error'] == 'invalid_json'

    def test_json_array_returns_400(self):
        r = self.client.post('/kremle/verify', json=[1, 2, 3])
        assert r.status_code == 400


# ── Headless=False (режим по умолчанию) ──────────────────────────────────────

class TestDefaultMode:
    def setup_method(self):
        self.client = TestClient(make_app(headless=False), raise_server_exceptions=False)

    def test_yandex_browser_gets_redirect(self):
        """В обычном режиме Яндекс-браузер получает редирект, не JSON."""
        r = self.client.get('/protected', headers={'User-Agent': YANDEX_UA}, follow_redirects=False)
        assert r.status_code == 302
        assert '/kremle/challenge' in r.headers.get('location', '')

    def test_challenge_returns_html(self):
        """В обычном режиме GET /kremle/challenge → HTML."""
        r = self.client.get('/kremle/challenge')
        assert r.status_code == 200
        assert 'text/html' in r.headers['content-type']
        assert b'<html' in r.content or b'<!DOCTYPE' in r.content or b'kremle' in r.content.lower()


# ── Сквозной headless flow ─────────────────────────────────────────────────────

class TestHeadlessFullFlow:
    """
    Полный headless flow:
    1. Яндекс-браузер → 403 {error: captcha_required}
    2. Фронт запрашивает GET /kremle/challenge → JSON вопросы
    3. Пользователь отвечает, фронт POST /kremle/verify → {passed: true}
    4. Повторный запрос к /protected — уже через сессию (verified=True)
    """

    def test_full_flow_correct(self):
        storage = MemoryStorage()
        app = FastAPI()
        KremleFastAPI(app, secret='headless-test', storage=storage,
                      headless=True, question_count=2, max_errors=0)

        @app.get('/protected')
        async def protected():
            return {'ok': True}

        client = TestClient(app, raise_server_exceptions=True)

        # Шаг 1: Яндекс-браузер блокируется
        r = client.get('/protected', headers={'User-Agent': YANDEX_UA})
        assert r.status_code == 403

        # Шаг 2: Получить вопросы
        r = client.get('/kremle/challenge')
        assert r.status_code == 200
        token = r.json()['token']

        # Шаг 3: Ответить правильно
        ch_data = storage.get(f'challenge:{token}')
        answers = {str(i): q['ans'] for i, q in enumerate(ch_data['questions'])}
        r = client.post('/kremle/verify', json={'token': token, 'answers': answers})
        assert r.json()['passed'] is True

        # Шаг 4: Теперь /protected доступен (сессия установлена)
        r = client.get('/protected', headers={'User-Agent': YANDEX_UA})
        assert r.status_code == 200
        assert r.json() == {'ok': True}


@pytest.mark.parametrize('mode', ['root', 'mount', 'proxy', 'stripped'])
def test_challenge_paths(mode):
    app = make_app(headless=False)
    root = '' if mode == 'root' else '/shop'
    path = '' if mode == 'stripped' else root
    if mode == 'mount':
        parent = FastAPI()
        parent.mount(root, app)
        app = parent
    scope_root = root if mode in ('proxy', 'stripped') else ''
    with TestClient(app, root_path=scope_root, headers={'user-agent': YANDEX_UA}) as client:
        redirect = client.get(path + '/protected', follow_redirects=False)
        assert redirect.status_code == 302
        assert redirect.headers['location'] == root + '/kremle/challenge'
        headers = {'accept': 'application/json'}
        blocked = client.get(path + '/protected', headers=headers)
        assert blocked.status_code == 403
        assert blocked.json()['challenge_url'] == redirect.headers['location']
        challenge = client.get(path + '/kremle/challenge', headers=headers)
        assert challenge.status_code == 200
        assert challenge.json()['verify_url'] == root + '/kremle/verify'
        form = client.get(path + '/kremle/challenge', headers={'accept': 'text/html'})
        assert form.status_code == 200
        assert root + '/kremle/verify' in form.text
        assert client.get(path + '/kremle/status').status_code == 200
