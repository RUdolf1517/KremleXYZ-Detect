# -*- coding: utf-8 -*-
"""Демо-приложение: то, что видит пользователь после `kremle-detect serve`."""

import pytest

pytest.importorskip('fastapi', reason='fastapi not installed')
pytest.importorskip('httpx', reason='httpx not installed')

from fastapi.testclient import TestClient  # noqa: E402

from kremle_detect.demo import build_app  # noqa: E402

YANDEX_UA = 'Mozilla/5.0 (Windows NT 10.0) YaBrowser/24.1 Yowser/2.5 Safari/537.36'
NORMAL_UA = 'Mozilla/5.0 (Windows NT 10.0) Chrome/120.0 Safari/537.36'


def client(policy=None, **kwargs):
    return TestClient(build_app(policy, **kwargs))



class TestPages:
    def test_index(self):
        response = client().get('/')
        assert response.status_code == 200
        assert 'kremle-detect demo' in response.text
        assert '/api/me' in response.text

    def test_stats_page(self):
        response = client().get('/stats')
        assert response.status_code == 200
        assert '/kremle/stats' in response.text

    def test_stats_page_shows_counters(self):
        c = client()
        c.get('/', headers={'User-Agent': NORMAL_UA})
        body = c.get('/kremle/stats').json()
        assert body['requests_total'] >= 1


class TestGuard:
    def test_normal_user_passes(self):
        c = client()
        assert c.get('/api/me', headers={'User-Agent': NORMAL_UA}).json() == {
            'ok': True, 'user': 'not-a-yandex-browser',
        }

    def test_yandex_browser_gets_json_403(self):
        c = client()
        response = c.get('/api/me', headers={
            'User-Agent': YANDEX_UA, 'Accept': 'application/json',
        })
        assert response.status_code == 403
        assert response.json()['error'] == 'captcha_required'

    def test_yandex_browser_redirected_on_html(self):
        c = client()
        response = c.get('/', headers={'User-Agent': YANDEX_UA, 'Accept': 'text/html'},
                         follow_redirects=False)
        # middleware отрабатывает раньше роута: навигация → редирект на капчу
        assert response.status_code == 302
        assert response.headers['location'] == '/kremle/challenge'

    def test_shadow_mode_blocks_nothing(self):
        c = client({signal: 'monitor' for signal in (
            'yandex_bot', 'yandex_browser', 'yandex_client_hints', 'yandex_referrer',
        )})
        response = c.get('/api/me', headers={
            'User-Agent': YANDEX_UA, 'Accept': 'application/json',
        })
        assert response.status_code == 200
        stats = c.get('/kremle/stats').json()
        assert stats['actions']['monitor'] >= 1
        assert stats['actions']['challenge'] == 0


class TestOps:
    def test_health(self):
        body = client().get('/kremle/health').json()
        assert body['status'] == 'ok'
        assert body['version']
        assert body['verified_ttl'] == 300

    def test_metrics(self):
        response = client().get('/kremle/metrics')
        assert response.status_code == 200
        assert 'kremle_requests_total' in response.text

    def test_challenge_payload_has_attribution(self):
        body = client().get('/kremle/challenge',
                            headers={'Accept': 'application/json'}).json()
        assert 'token' in body and body['questions']
        assert 'attribution' in body


class TestFullCycleOnDemo:
    def test_pass_then_logout(self):
        c = client()
        challenge = c.get('/kremle/challenge',
                          headers={'Accept': 'application/json'}).json()
        engine = c.app.state.kremle.engine
        stored = engine.get_challenge(challenge['token'])
        answers = {str(i): q['ans'] for i, q in enumerate(stored.questions)}

        assert c.post('/kremle/verify', json={
            'token': challenge['token'], 'answers': answers,
        }).json()['passed'] is True

        # пройдено — Яндекс-UA пропускается
        assert c.get('/api/me', headers={
            'User-Agent': YANDEX_UA, 'Accept': 'application/json',
        }).status_code == 200

        assert c.post('/kremle/logout').status_code == 200
        assert c.get('/api/me', headers={
            'User-Agent': YANDEX_UA, 'Accept': 'application/json',
        }).status_code == 403


class TestEntrypoint:
    def test_main_runs_uvicorn_with_env_port(self, monkeypatch):
        import uvicorn

        from kremle_detect import demo

        calls = {}

        def fake_run(app, host, port, log_level):
            calls.update(host=host, port=port, log_level=log_level)

        monkeypatch.setattr(uvicorn, 'run', fake_run)
        monkeypatch.setenv('KREMLE_DEMO_PORT', '8123')
        monkeypatch.delenv('KREMLE_DEMO_POLICY', raising=False)
        demo.main()
        assert calls == {'host': '0.0.0.0', 'port': 8123, 'log_level': 'info'}

    def test_main_monitor_env_enables_shadow(self, monkeypatch):
        import uvicorn

        from kremle_detect import demo

        captured = {}
        monkeypatch.setattr(uvicorn, 'run', lambda app, **kw: captured.update(app=app))
        monkeypatch.setenv('KREMLE_DEMO_POLICY', 'monitor')
        demo.main(port=9000)
        # в shadow-режиме движок не блокирует, но решение всё равно принимает
        assert captured['app'].state.kremle.engine.policy.get('yandex_browser') == 'monitor'

    def test_explicit_port_wins_over_env(self, monkeypatch):
        import uvicorn

        from kremle_detect import demo

        ports = []
        monkeypatch.setattr(uvicorn, 'run',
                            lambda app, host, port, log_level: ports.append(port))
        monkeypatch.setenv('KREMLE_DEMO_PORT', '8123')
        demo.main(port=7000)
        assert ports == [7000]

    def test_pages_have_expected_hooks(self):
        from kremle_detect import demo

        assert 'fetch(' in demo._INDEX_HTML
        assert '/kremle/stats' in demo._STATS_HTML
        assert 'Яндекс' in demo._INDEX_HTML

    def test_stats_page_explains_locked_ops_routes(self):
        """401 на /kremle/stats — не «пустая таблица», а инструкция с токеном."""
        from kremle_detect import demo

        assert 'r.status === 401' in demo._STATS_HTML
        assert 'Bearer' in demo._STATS_HTML

    def test_stats_page_renders_against_live_app(self):
        page = client().get('/stats')
        assert page.status_code == 200
        assert 'опс-роуты закрыты' in page.text


class TestSecretFromEnv:
    """Пустая переменная окружения — это «не задано», а не пустой ключ."""

    def test_empty_secret_env_does_not_crash(self, monkeypatch):
        from kremle_detect import demo

        monkeypatch.setenv('KREMLE_SECRET', '')
        app = demo.build_app()
        assert app.state.kremle.engine.secret  # дефолт демо, а не ValueError

    def test_own_secret_from_env(self, monkeypatch):
        from kremle_detect import demo

        monkeypatch.setenv('KREMLE_SECRET', 'мой-ключ')
        app = demo.build_app()
        assert app.state.kremle.engine.secret == 'мой-ключ'


class TestSessionDependency:
    """Без itsdangerous Starlette не даёт SessionMiddleware — сообщение должно быть внятным."""

    def test_missing_itsdangerous_gives_clear_error(self, monkeypatch):
        from kremle_detect.integrations import fastapi_ext

        monkeypatch.setattr(fastapi_ext, 'SessionMiddleware', None)
        with pytest.raises(RuntimeError) as exc:
            build_app()
        assert 'itsdangerous' in str(exc.value)


class TestImagesInDemo:
    """Картинки в капче можно проверить без Яндекс Браузера и без сети."""

    def test_sample_image_question_has_inline_picture(self):
        c = client(sample_image=True)
        payload = c.get('/kremle/challenge', headers={'Accept': 'application/json'}).json()

        assert len(payload['questions']) == 1
        images = payload['questions'][0]['images']
        assert images and images[0]['url'].startswith('data:image/svg+xml')
        assert images[0]['alt']

    def test_challenge_page_knows_about_images(self):
        c = client(sample_image=True)
        html = c.get('/kremle/challenge').text

        assert 'id="qimages"' in html
        assert 'renderImages' in html
        assert 'data:image/svg+xml' in html

    def test_env_flag_enables_images(self, monkeypatch):
        from kremle_detect import demo

        monkeypatch.setenv('KREMLE_QUESTIONS_IMAGES', '1')
        app = demo.build_app()
        assert app.state.kremle.engine.questions_images is True

    def test_env_flag_off_by_default(self, monkeypatch):
        from kremle_detect import demo

        monkeypatch.delenv('KREMLE_QUESTIONS_IMAGES', raising=False)
        app = demo.build_app()
        assert app.state.kremle.engine.questions_images is False

    def test_sample_image_flag_via_env(self, monkeypatch):
        from kremle_detect import demo

        monkeypatch.setenv('KREMLE_DEMO_SAMPLE_IMAGE', '1')
        app = demo.build_app()
        engine = app.state.kremle.engine
        assert engine.only_extra is True
        assert engine.question_count == 1
        assert engine.extra_questions[0]['images']


class TestRedisFromEnv:
    """`KREMLE_REDIS_URL` в демо — единственный способ показать общее хранилище."""

    def test_redis_url_builds_redis_storage(self, monkeypatch):
        from kremle_detect import demo
        from kremle_detect import storage as storage_module

        made = {}

        class FakeRedisStorage:
            def __init__(self, url=None):
                made['url'] = url

        monkeypatch.setattr(storage_module, 'RedisStorage', FakeRedisStorage)
        monkeypatch.setenv('KREMLE_REDIS_URL', 'redis://example:6379/0')
        app = demo.build_app()
        assert made['url'] == 'redis://example:6379/0'
        # движок получил именно это хранилище, а не MemoryStorage по умолчанию
        assert isinstance(app.state.kremle.engine.storage, FakeRedisStorage)

    def test_no_url_means_memory(self, monkeypatch):
        from kremle_detect import demo
        from kremle_detect.storage import MemoryStorage

        monkeypatch.delenv('KREMLE_REDIS_URL', raising=False)
        app = demo.build_app()
        assert isinstance(app.state.kremle.engine.storage, MemoryStorage)


class TestServeBanner:
    """Баннер после запуска — единственная обратная связь `kremle-detect serve`."""

    @staticmethod
    def _run_main(monkeypatch, capsys, **kwargs):
        import uvicorn

        from kremle_detect import demo

        monkeypatch.setattr(uvicorn, 'run', lambda *a, **kw: None)
        demo.main(port=8123, **kwargs)
        return capsys.readouterr().out

    def test_banner_without_images(self, monkeypatch, capsys):
        out = self._run_main(monkeypatch, capsys)
        assert 'kremle-detect demo → http://localhost:8123' in out
        assert 'challenge' in out
        assert 'рисунки выключены' in out

    def test_banner_counts_cached_images(self, monkeypatch, capsys):
        from kremle_detect import images

        monkeypatch.setattr(images, 'stats', lambda cache_dir: {'count': 7})
        monkeypatch.setattr(images, 'has_image', lambda url: True)
        out = self._run_main(monkeypatch, capsys, questions_images=True)
        assert '7 рисунков в локальном кеше' in out

    def test_banner_reports_tracing_and_json_logs(self, monkeypatch, capsys):
        import logging

        from kremle_detect import telemetry

        logger = logging.getLogger('kremle')
        before = (list(logger.handlers), logger.level, logger.propagate)
        monkeypatch.setenv('KREMLE_OTEL_ENDPOINT', 'http://localhost:4318')
        monkeypatch.setenv('KREMLE_LOG_JSON', '1')
        monkeypatch.setattr(telemetry, 'setup_tracing', lambda **kw: True)
        try:
            out = self._run_main(monkeypatch, capsys)
        finally:
            # JSON-логи — глобальное состояние: другие тесты его не заказывали
            handlers, level, propagate = before
            logger.handlers[:] = handlers
            logger.setLevel(level)
            logger.propagate = propagate
        assert 'трейсы: OTLP включён' in out
        assert 'логи: JSON в stderr' in out

    def test_banner_warns_about_hotlinks(self, monkeypatch, capsys):
        from kremle_detect import images
        from kremle_detect.questions import sdamgia

        monkeypatch.setattr(images, 'stats', lambda cache_dir: {'count': 0})
        monkeypatch.setattr(images, 'has_image', lambda url: False)
        # демо смотрит кеш по каждой категории — считаем только «math»
        monkeypatch.setattr(
            sdamgia, 'read_cache',
            lambda cat, cache_dir=None: {'questions': [
                {'images': [{'url': 'https://example.com/a.png'},
                            {'url': 'https://example.com/b.png'}]},
            ]} if cat == 'math' else None,
        )
        out = self._run_main(monkeypatch, capsys, questions_images=True)
        # два рисунка не скачаны — про них честно сказано, а не «всё хорошо»
        assert '2 горячих ссылок' in out
        assert '--download' in out


class TestVerifyUrlBehindProxy:
    """За прокси Host бывает внутренним — браузер не должен ходить на localhost."""

    def test_verify_url_is_relative(self):
        c = client()
        payload = c.get('/kremle/challenge', headers={
            'Accept': 'application/json', 'Host': 'example.com',
        }).json()
        assert payload['verify_url'] == '/kremle/verify'

    def test_verify_url_keeps_mount_prefix(self):
        from kremle_detect.demo import build_app

        c = TestClient(build_app(), root_path='/sub')
        payload = c.get('/kremle/challenge', headers={
            'Accept': 'application/json',
        }).json()
        assert payload['verify_url'] == '/sub/kremle/verify'

    def test_verify_url_ignores_internal_host(self):
        c = client()
        payload = c.get('/kremle/challenge', headers={
            'Accept': 'application/json', 'Host': '127.0.0.1:8000',
        }).json()
        assert not payload['verify_url'].startswith('http')


@pytest.mark.parametrize('token', ['', 'demo-probe-token'])
def test_container_healthcheck(monkeypatch, token, capsys):
    from scripts import docker_health

    monkeypatch.setenv('KREMLE_OPS_TOKEN', token)
    app = build_app()
    http = TestClient(app)
    assert http.get('/kremle/health').status_code == (401 if token else 200)

    class Connection:
        def request(self, method, path, headers):
            self.status = http.request(method, path, headers=headers).status_code

        def getresponse(self):
            return self

        def close(self):
            pass

    monkeypatch.setattr(docker_health, 'HTTPConnection', lambda *a, **kw: Connection())
    assert docker_health.healthy()

    def unavailable(*args, **kwargs):
        raise RuntimeError('storage unavailable')

    monkeypatch.setattr(app.state.kremle.engine.storage, 'set', unavailable)
    assert not docker_health.healthy()
    if token:
        captured = capsys.readouterr()
        assert token not in captured.out + captured.err
