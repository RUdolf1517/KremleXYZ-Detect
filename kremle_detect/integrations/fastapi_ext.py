# -*- coding: utf-8 -*-
"""
FastAPI / Starlette интеграция KremleDetect.

Использование:
    from fastapi import FastAPI
    from kremle_detect.integrations.fastapi_ext import KremleFastAPI

    app = FastAPI()
    kremle = KremleFastAPI(app, categories=['math'], question_count=10, secret='...')

Тяжёлые синхронные вызовы (движок капчи, Redis) выполняются в threadpool,
чтобы не блокировать event loop: ``async_offload=True`` (по умолчанию).
"""

from __future__ import annotations

import os
from typing import Callable, List, Optional, Sequence

from .. import __version__
from ..captcha import CaptchaEngine, NoQuestionsError
from ..detector import detect
from ..images import RESPONSE_HEADERS as IMAGE_RESPONSE_HEADERS, read_image
from ..ip import client_ip, ip_matches
from ..metrics import health_payload
from ..session import (
    DEFAULT_PENDING_TTL, NEXT_KEY, SESSION_KEY, TOKEN_KEY, build_verification,
    clear_pending, is_verified, mark_pending, pending_reason, remaining_seconds,
)
from ..storage import BaseStorage, MemoryStorage, RedisStorage
from ..widget import headers as widget_headers, read_bundle
from ._common import (
    NO_QUESTIONS_ERROR, NO_QUESTIONS_HTML,
    OPS_UNAUTHORIZED,
    accepts_json,
    blocked_payload,
    captcha_headers,
    challenge_payload,
    no_store_headers,
    is_document_request,
    ops_authorized,
    ops_token_from_env,
    ops_unauthorized_headers,
    render_captcha_html,
    warn_ops_open_once,
    wants_json,
)

# FastAPI/Starlette are optional dependencies but this file is only imported
# when they are available.  Module-level imports are required so that FastAPI
# can resolve type annotations via func.__globals__ when registering routes
# that are defined inside init_app() closures.
try:
    from fastapi import Request
    from fastapi.responses import (
        HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response,
    )
    from starlette.concurrency import run_in_threadpool
    from starlette.middleware.sessions import SessionMiddleware
except ImportError:  # pragma: no cover - зависит от окружения
    # SessionMiddleware отсутствует, если не установлен itsdangerous: сам Starlette
    # импортируется вместе с fastapi, а его SessionMiddleware — нет.
    SessionMiddleware = None  # type: ignore[assignment,misc]  # опциональная зависимость


def _ip_in_whitelist(ip: str, whitelist: list) -> bool:
    return ip_matches(ip, whitelist)


def _client_ip(request, trusted_proxies=None) -> str:
    """IP клиента; X-Forwarded-For учитывается только от доверенных прокси."""
    peer = request.client.host if request.client else ''
    return client_ip(peer, request.headers.get('x-forwarded-for', ''), trusted_proxies)


def _storage_name(storage: BaseStorage) -> str:
    if isinstance(storage, RedisStorage):
        return 'redis'
    if isinstance(storage, MemoryStorage):
        return 'memory'
    return type(storage).__name__


def _root(request) -> str:
    return (request.scope.get('root_path') or '').rstrip('/')


def _route_path(request) -> str:
    # ASGI-сервер может передать полный путь или уже убрать префикс.
    root = _root(request)
    path = request.scope['path']
    if root and (path == root or path.startswith(root + '/')):
        return path[len(root):] or '/'
    return path


def _challenge_response(request, reason, as_json):
    url = _root(request) + '/kremle/challenge'
    if as_json:
        payload = challenge_payload(reason)
        payload['challenge_url'] = url
        return JSONResponse(payload, status_code=403, headers=no_store_headers())
    return RedirectResponse(url, status_code=302)


class KremleFastAPI:
    """
    FastAPI-интеграция.

    Добавляет middleware + роуты /kremle/challenge, /kremle/verify, /kremle/status,
    /kremle/logout, /kremle/health, /kremle/stats, /kremle/metrics.
    """

    def __init__(
        self,
        app=None,
        categories: Optional[Sequence[str]] = None,
        question_count: int = 15,
        max_errors: int = 3,
        secret: str | Sequence[str] = 'kremle-default-secret',
        skip_paths: Optional[Sequence[str]] = None,
        storage: Optional[BaseStorage] = None,
        rate_limit: int = 10,
        rate_window: int = 600,
        whitelist: Optional[List[str]] = None,
        template: Optional[str] = None,
        on_detect: Optional[Callable] = None,
        on_pass: Optional[Callable] = None,
        on_fail: Optional[Callable] = None,
        extra_questions: Optional[list] = None,
        only_extra: bool = False,
        fail_threshold: int = 0,
        blacklist_ttl: int = 86400,
        headless: bool = False,
        trusted_proxies: Optional[Sequence[str]] = None,
        challenge_rate_limit: int = 60,
        policy: Optional[dict] = None,
        sample_rate: float = 1.0,
        metrics_enabled: bool = True,
        verified_ttl: int = 86400,
        bind_ip: bool = False,
        bind_ua: bool = False,
        questions_source: str = 'auto',
        mixed_ratio: float = 0.5,
        questions_images: bool = False,
        images_cache_dir: Optional[str] = None,
        images_prefix: str = '/kremle/img/',
        adaptive: bool = True,
        adaptive_threshold: int = 3,
        adaptive_extra_questions: int = 2,
        json_api: bool = True,
        sticky_referrer: bool = True,
        sticky_ttl: int = DEFAULT_PENDING_TTL,
        overlay: bool = False,
        enable_ops_routes: bool = True,
        ops_token: Optional[str] = None,
        async_offload: bool = True,
        csp_policy: Optional[str] = None,
    ):
        self.engine = CaptchaEngine(
            categories=categories,
            question_count=question_count,
            max_errors=max_errors,
            secret=secret,
            storage=storage,
            rate_limit=rate_limit,
            rate_window=rate_window,
            on_detect=on_detect,
            on_pass=on_pass,
            on_fail=on_fail,
            extra_questions=extra_questions,
            only_extra=only_extra,
            fail_threshold=fail_threshold,
            blacklist_ttl=blacklist_ttl,
            challenge_rate_limit=challenge_rate_limit,
            policy=policy,
            sample_rate=sample_rate,
            metrics_enabled=metrics_enabled,
            verified_ttl=verified_ttl,
            bind_ip=bind_ip,
            bind_ua=bind_ua,
            questions_source=questions_source,
            mixed_ratio=mixed_ratio,
            questions_images=questions_images,
            images_cache_dir=images_cache_dir,
            images_prefix=images_prefix,
            adaptive=adaptive,
            adaptive_threshold=adaptive_threshold,
            adaptive_extra_questions=adaptive_extra_questions,
        )
        self.skip_paths = list(skip_paths or ['/docs', '/openapi.json', '/redoc'])
        self.whitelist = whitelist or []
        self.custom_template = template
        # SessionMiddleware ждёт строку: для куки берём первый ключ,
        # движку уходит весь список (старые ключи принимаются при проверке)
        self.secret = secret[0] if isinstance(secret, (list, tuple)) else secret
        self.headless = headless
        self.json_api = json_api
        self.sticky_referrer = bool(sticky_referrer)
        self.sticky_ttl = int(sticky_ttl)
        self.overlay = bool(overlay)
        self.enable_ops_routes = enable_ops_routes
        # Токен опс-роутов: параметр важнее окружения, пустая строка — «нет».
        self.ops_token = ops_token or ops_token_from_env()
        if self.enable_ops_routes and not self.ops_token:
            warn_ops_open_once()
        self.async_offload = async_offload
        self.csp_policy = csp_policy
        # None → авто (loopback + приватные сети), [] → не доверять никому
        self.trusted_proxies = None if trusted_proxies is None else list(trusted_proxies)
        self.bind_ip = bind_ip
        self.bind_ua = bind_ua

        if app is not None:
            self.init_app(app)

    # ── вспомогательное ──────────────────────────────────────────────────────

    async def _run(self, func, *args, **kwargs):
        """
        Выполняет синхронную операцию в threadpool (Redis/движок не блокируют
        event loop). При ``async_offload=False`` — вызывает напрямую.
        """
        if self.async_offload:
            return await run_in_threadpool(func, *args, **kwargs)
        return func(*args, **kwargs)

    def _wants_json(self, request) -> bool:
        if self.headless:
            return True
        if not self.json_api:
            return False
        return wants_json(
            request.headers.get('accept'),
            request.headers.get('x-requested-with'),
            _route_path(request),
        )

    def _is_document(self, request) -> bool:
        """Переход по ссылке, а не подзагрузка и не API-вызов."""
        return is_document_request(
            request.headers.get('accept'),
            request.headers.get('x-requested-with'),
            request.method,
            request.headers.get('sec-fetch-dest'),
        )

    def _is_verified(self, request, ip: Optional[str] = None) -> bool:
        state = request.session.get(SESSION_KEY)
        ok = is_verified(
            state,
            ip=ip,
            ua=request.headers.get('user-agent'),
            bind_ip=self.bind_ip,
            bind_ua=self.bind_ua,
        )
        if not ok and state is not None:
            request.session.pop(SESSION_KEY, None)
        return ok

    # ── инициализация ────────────────────────────────────────────────────────

    def init_app(self, app) -> None:
        engine = self.engine
        skip_paths = self.skip_paths
        whitelist = self.whitelist
        custom_template = self.custom_template
        headless = self.headless
        trusted_proxies = self.trusted_proxies
        enable_ops = self.enable_ops_routes
        ops_token = self.ops_token
        template_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'templates')
        wants_json_fn = self._wants_json
        is_verified_fn = self._is_verified
        is_document_fn = self._is_document
        run = self._run
        sticky_referrer = self.sticky_referrer
        sticky_ttl = self.sticky_ttl
        overlay = self.overlay

        @app.middleware('http')
        async def kremle_guard(request: Request, call_next):
            path = _route_path(request)

            if path.startswith('/kremle/') or any(path.startswith(s) for s in skip_paths):
                return await call_next(request)

            ip = _client_ip(request, trusted_proxies)

            if is_verified_fn(request, ip=ip):
                return await call_next(request)

            # IP whitelist / blacklist
            if whitelist and _ip_in_whitelist(ip, whitelist):
                return await call_next(request)
            if await run(engine.is_whitelisted, ip):
                return await call_next(request)

            await run(engine.metrics.count_request)

            if await run(engine.is_blacklisted, ip):
                await run(engine.metrics.count_blocked, 'blacklisted')
                if wants_json_fn(request):
                    return JSONResponse(blocked_payload('blacklisted'), status_code=403,
                                        headers=no_store_headers())
                return PlainTextResponse('Доступ заблокирован.', status_code=403)

            headers = {
                'User-Agent': request.headers.get('user-agent', ''),
                'Referer': request.headers.get('referer', ''),
                'Sec-CH-UA': request.headers.get('sec-ch-ua', ''),
                'Sec-CH-UA-Full-Version-List': request.headers.get(
                    'sec-ch-ua-full-version-list', ''
                ),
            }
            detection = detect(headers)
            decision = await run(engine.decide, detection)
            await run(engine.record_decision, decision, ip)

            if decision.action == 'monitor':
                return await call_next(request)
            if decision.action == 'block':
                if wants_json_fn(request):
                    return JSONResponse(blocked_payload(decision.reason or 'blocked'),
                                        status_code=403, headers=no_store_headers())
                return PlainTextResponse('Доступ заблокирован.', status_code=403)
            if decision.action == 'challenge':
                request.session[NEXT_KEY] = str(request.url.replace(path=_root(request) + path))
                if overlay:
                    # «Поверх страницы»: долг ставим при любом сигнале — по
                    # нему окно понимает, что показывать капчу. Переход по
                    # ссылке пропускаем, данные (fetch/API) — нет.
                    mark_pending(request.session, decision.reason, sticky_ttl)
                    if is_document_fn(request):
                        return await call_next(request)
                elif sticky_referrer and detection.referrer:
                    # Referer поисковика приходит только с первым запросом: без
                    # записи в сессии капча обходится стиранием её адреса.
                    mark_pending(request.session, decision.reason, sticky_ttl)
                return _challenge_response(request, decision.reason, wants_json_fn(request))

            sticky = sticky_referrer or overlay
            reason = pending_reason(request.session, sticky_ttl) if sticky else None
            if reason:
                await run(engine.metrics.count_detect, reason, 'challenge')
                request.session[NEXT_KEY] = str(request.url.replace(path=_root(request) + path))
                if overlay and is_document_fn(request):
                    return await call_next(request)
                return _challenge_response(request, reason, wants_json_fn(request))

            return await call_next(request)

        @app.get('/kremle/challenge')
        async def kremle_challenge(request: Request):
            ip = _client_ip(request, trusted_proxies)
            if await run(engine.check_challenge_limit, ip):
                return JSONResponse(
                    {'error': 'too_many_requests'},
                    status_code=429,
                    # окно лимита известно — говорим клиенту, когда пробовать снова
                    headers={'Cache-Control': 'no-store',
                             'Retry-After': str(engine.rate_window)},
                )
            await run(engine.track_challenge, ip)

            as_json = headless or accepts_json(request.headers.get('accept', ''))
            try:
                ch = await run(engine.create_challenge, ip)
            except NoQuestionsError:
                headers = captcha_headers(self.csp_policy)
                if as_json:
                    return JSONResponse({'error': NO_QUESTIONS_ERROR}, status_code=503, headers=headers)
                return HTMLResponse(NO_QUESTIONS_HTML, status_code=503, headers=headers)
            request.session[TOKEN_KEY] = ch.token

            # Относительный URL, а не абсолютный: request.url_for() собирает его
            # из Host, а за обратным прокси/в песочнице Host бывает внутренним
            # (127.0.0.1:8000). Тогда браузер стучится по этому адресу к себе
            # и капча «не отправляется» с ошибкой соединения.
            root_path = _root(request)
            verify_url = root_path + str(request.app.url_path_for('kremle_verify'))

            # to_dict — чистая сериализация без I/O, threadpool не нужен
            data = ch.to_dict(verify_url=verify_url, max_errors=ch.max_errors)
            no_store = captcha_headers(self.csp_policy)

            if as_json:
                return JSONResponse(data, headers=no_store)

            tpl_path = custom_template or os.path.join(template_dir, 'kremle_captcha.html')
            try:
                with open(tpl_path, encoding='utf-8') as f:
                    html = f.read()
            except OSError as e:
                raise RuntimeError(
                    f'Не удалось открыть шаблон капчи: {tpl_path!r} — {e}'
                ) from e

            # `</script>` в тексте вопроса вырывался из шаблона — экранируем
            html = render_captcha_html(html, data)
            return HTMLResponse(html, headers=no_store)

        @app.post('/kremle/verify')
        async def kremle_verify(request: Request):
            try:
                data = await request.json()
            except (ValueError, TypeError):
                return JSONResponse({'error': 'invalid_json'}, status_code=400)
            if not isinstance(data, dict):
                return JSONResponse({'error': 'invalid_json'}, status_code=400)

            token = data.get('token') or request.session.get(TOKEN_KEY, '')
            answers = data.get('answers', {})
            fingerprint = data.get('fingerprint')
            ip = _client_ip(request, trusted_proxies)

            result = await run(engine.verify, token, answers, ip=ip, fingerprint=fingerprint)
            request.session.pop(TOKEN_KEY, None)

            if result['passed']:
                clear_pending(request.session)
                request.session[SESSION_KEY] = build_verification(
                    ip=ip,
                    ua=request.headers.get('user-agent'),
                    ttl=engine.verified_ttl,
                )
                next_url = request.session.pop(NEXT_KEY, _root(request) + '/')
                result['redirect'] = next_url
            else:
                result['redirect'] = None

            return JSONResponse(result, headers=captcha_headers(self.csp_policy))

        @app.get('/kremle/status')
        async def kremle_status(request: Request):
            state = request.session.get(SESSION_KEY)
            # IP обязателен: при bind_ip гард проверяет и его, поэтому /status
            # не должен отвечать «пройдено» на другом адресе.
            verified = is_verified(
                state,
                ip=_client_ip(request, trusted_proxies),
                ua=request.headers.get('user-agent'),
                bind_ip=self.bind_ip,
                bind_ua=self.bind_ua,
            )
            pending = None if verified else pending_reason(
                request.session,
                sticky_ttl if (sticky_referrer or overlay) else None,
            )
            return JSONResponse({
                'verified': verified,
                'expires_in': remaining_seconds(state),
                'pending': bool(pending),
                'reason': pending,
                'challenge_url': _root(request) + '/kremle/challenge' if pending else None,
                'overlay': overlay,
            }, headers=captcha_headers(self.csp_policy))

        @app.post('/kremle/logout')
        async def kremle_logout(request: Request):
            request.session.pop(SESSION_KEY, None)
            request.session.pop(TOKEN_KEY, None)
            request.session.pop(NEXT_KEY, None)
            # Долг капчи переживает выход: иначе /kremle/logout = «отмени капчу».
            return JSONResponse({'verified': False},
                                headers=captcha_headers(self.csp_policy))

        @app.get('/kremle/widget/{name}')
        async def kremle_widget(name: str):
            """Собранный виджет без React: один файл, один <script>."""
            payload = await run(read_bundle, name)
            if payload is None:
                return PlainTextResponse(
                    'Виджет не собран. В исходниках: cd kremle-widget && npm run build',
                    status_code=404,
                    headers={'Cache-Control': 'no-store'},
                )
            return Response(payload, headers=widget_headers())

        @app.get('/kremle/img/{key}')
        async def kremle_image(key: str):
            """Картинка задания из локального кеша (см. ``kremle_detect.images``)."""
            entry = await run(read_image, key, engine.images_cache_dir)
            if entry is None:
                return PlainTextResponse('', status_code=404, headers={'Cache-Control': 'no-store'})
            return Response(
                entry['bytes'],
                media_type=entry['content_type'],
                headers=IMAGE_RESPONSE_HEADERS,
            )

        if enable_ops:
            def ops_denied():
                """401 для опс-роутов: токена нет или он не тот."""
                return JSONResponse(
                    dict(OPS_UNAUTHORIZED), status_code=401,
                    headers={**ops_unauthorized_headers(), 'Content-Type': 'application/json'},
                )

            @app.get('/kremle/health')
            async def kremle_health(request: Request):
                if not ops_authorized(request.headers.get('authorization'), ops_token):
                    return ops_denied()
                storage = engine.storage
                payload = await run(
                    health_payload,
                    version=__version__,
                    storage=storage,
                    storage_name=_storage_name(storage),
                    questions=await run(engine.questions_health),
                    extra={
                        'sample_rate': engine.sample_rate,
                        'policy': dict(engine.policy),
                        'verified_ttl': engine.verified_ttl,
                        'questions_source': engine.questions_source,
                        'questions_images': engine.questions_images,
                        'async_offload': self.async_offload,
                    },
                )
                return JSONResponse(payload, status_code=200 if payload['storage_ok'] else 503)

            @app.get('/kremle/stats')
            async def kremle_stats(request: Request):
                if not ops_authorized(request.headers.get('authorization'), ops_token):
                    return ops_denied()
                return JSONResponse(await run(engine.metrics.snapshot))

            @app.get('/kremle/metrics')
            async def kremle_metrics(request: Request):
                if not ops_authorized(request.headers.get('authorization'), ops_token):
                    return ops_denied()
                text = await run(engine.metrics.prometheus)
                return PlainTextResponse(text, media_type='text/plain; version=0.0.4; charset=utf-8')

        # SessionMiddleware must be added AFTER kremle_guard so that it ends up as
        # the outermost middleware (Starlette builds the stack in reverse order of
        # registration — last registered = outermost = runs first on incoming requests).
        has_session = any(
            getattr(m, 'cls', None) is not None and
            m.cls.__name__ == 'SessionMiddleware'
            for m in getattr(app, 'user_middleware', [])
        )
        if not has_session:
            if SessionMiddleware is None:
                raise RuntimeError(
                    'Для сессий капчи нужен itsdangerous: '
                    'pip install "kremle-detect[fastapi]" (или itsdangerous)'
                )
            app.add_middleware(SessionMiddleware, secret_key=self.secret)
