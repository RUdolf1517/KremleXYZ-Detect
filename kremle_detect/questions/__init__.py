# -*- coding: utf-8 -*-
"""
Банк вопросов по категориям.

Категории:
  - math       — задания из ЕГЭ по профильной математике
  - physics    — задания из ЕГЭ по физике
  - russian    — каверзные вопросы по русскому языку
  - literature — сложные вопросы по литературе
"""

from __future__ import annotations

import logging
import random
from copy import deepcopy
from typing import Dict, List, Optional, Sequence

from ..deprecations import warn_deprecated
from ._validation import validate_questions as validate_questions
from .literature import QUESTIONS as LITERATURE_QUESTIONS
from .math import QUESTIONS as MATH_QUESTIONS
from .physics import QUESTIONS as PHYSICS_QUESTIONS
from .russian import QUESTIONS as RUSSIAN_QUESTIONS
from .sdamgia import (  # noqa: F401 — публичный API провайдера
    BASE_URLS, SOURCE as SDAMGIA_SOURCE, SUBJECTS as SDAMGIA_SUBJECTS,
    build_distractors, build_question, cache_age, cache_path, default_cache_dir,
    fetch_questions as fetch_sdamgia_questions, load_cached_questions,
    parse_problem_html, read_cache, sync as sync_sdamgia, write_cache,
)

logger = logging.getLogger('kremle')

#: Публичные имена источников. ``builtin`` и ``auto`` — исторические: первое
#: стало алиасом ``own``, второе осталось самостоятельным режимом.
SOURCES = ('auto', 'own', 'builtin', 'sdamgia', 'own+sdamgia')

#: Алиасы: старые имена работают как раньше (до 3.0).
SOURCE_ALIASES = {'builtin': 'own'}

#: Смешанный режим: свои + «Решу ЕГЭ» в одной капче.
MIXED_SOURCE = 'own+sdamgia'

#: Доли источников по умолчанию для смешанного режима.
DEFAULT_MIXED_RATIO = 0.5

#: Порог «кеш «Решу ЕГЭ» устарел» для /kremle/health, в часах.
#: Синхронизация идёт по расписанию; двое суток без обновления — повод
#: посмотреть, жив ли cron, а не ждать, пока банк опустеет.
DEFAULT_STALE_CACHE_HOURS = 48

CATEGORIES: Dict[str, list] = {
    'math': MATH_QUESTIONS,
    'physics': PHYSICS_QUESTIONS,
    'russian': RUSSIAN_QUESTIONS,
    'literature': LITERATURE_QUESTIONS,
}

ALL_CATEGORY_NAMES = tuple(CATEGORIES.keys())


def _builtin_pool(cats: Sequence[str]) -> List[dict]:
    pool: List[dict] = []
    for cat in cats:
        for q in CATEGORIES[cat]:
            entry = deepcopy(q)
            entry['category'] = cat
            pool.append(entry)
    return pool


def normalize_source(source: str) -> str:
    """
    Привести имя источника к публичному виду.

    ``builtin`` — устаревший алиас ``own``: с 2.14.0 вызывает
    ``DeprecationWarning`` и будет удалён в 3.0 (см. :mod:`kremle_detect.deprecations`).

    Пример:
        normalize_source('builtin')      # 'own' + DeprecationWarning
        normalize_source('own+sdamgia')  # 'own+sdamgia'
    """
    if source not in SOURCES:
        raise ValueError(
            f'source должен быть одним из {SOURCES}, получено {source!r}'
        )
    if source in SOURCE_ALIASES:
        # Алиас живёт до 3.0: предупреждаем один раз за вызов, а не молча
        # подменяем значение — иначе пользователь узнает об удалении из трейсбека.
        warn_deprecated(
            f'source={source!r}',
            since='2.14.0',
            remove_in='3.0',
            hint=f'используйте source={SOURCE_ALIASES[source]!r}',
        )
    return SOURCE_ALIASES.get(source, source)


def validate_mixed_ratio(ratio: float) -> float:
    """
    Доля вопросов портала в смешанном челлендже: 0..1.

    Пример:
        validate_mixed_ratio(0.5)   # 0.5
        validate_mixed_ratio(1.5)   # ValueError
    """
    try:
        value = float(ratio)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f'mixed_ratio должен быть числом 0..1, получено {ratio!r}'
        ) from exc
    if not 0.0 <= value <= 1.0:
        raise ValueError(f'mixed_ratio должен быть в диапазоне 0..1, получено {ratio!r}')
    return value


def _mark_source(questions: List[dict], kind: str) -> List[dict]:
    """Проставить ``source_kind`` (``own`` / ``sdamgia``) каждому вопросу."""
    for question in questions:
        question['source_kind'] = kind
    return questions


def mix_questions(
    own_pool: List[dict],
    portal_pool: List[dict],
    count: Optional[int],
    ratio: float = DEFAULT_MIXED_RATIO,
    rng: Optional[random.Random] = None,
    shuffle: bool = True,
) -> List[dict]:
    """
    Собрать челлендж из двух источников в заданной пропорции.

    Если одного источника не хватает (пуст кеш портала, кончились свои
    вопросы), добор идёт из другого — лучше челлендж целиком, чем половина.

    При ``shuffle=False`` состав и порядок детерминированы: берутся первые
    задания каждого пула в исходном порядке, без вызовов RNG.

    Пример:
        mix_questions(own=мои, portal=портал, count=15, ratio=0.5)
    """
    own_pool, portal_pool = list(own_pool), list(portal_pool)
    if shuffle:
        rng = rng or random.Random()
        rng.shuffle(own_pool)
        rng.shuffle(portal_pool)
    if count is None:
        return _mark_source(own_pool, 'own') + _mark_source(portal_pool, 'sdamgia')

    want_portal = int(round(count * ratio)) if portal_pool else 0
    want_portal = min(want_portal, len(portal_pool))
    want_own = min(count - want_portal, len(own_pool))

    # добираем недостающее другим источником
    missing = count - want_portal - want_own
    if missing > 0:
        extra_own = min(missing, len(own_pool) - want_own)
        want_own += extra_own
        missing -= extra_own
    if missing > 0:
        want_portal += min(missing, len(portal_pool) - want_portal)

    mixed = _mark_source(own_pool[:want_own], 'own')
    mixed += _mark_source(portal_pool[:want_portal], 'sdamgia')
    if shuffle:
        assert rng is not None
        rng.shuffle(mixed)
    return mixed


def get_questions(
    categories: Optional[Sequence[str]] = None,
    count: Optional[int] = None,
    shuffle: bool = True,
    source: str = 'auto',
    cache_dir: Optional[str] = None,
    allow_images: bool = False,
    mixed_ratio: float = DEFAULT_MIXED_RATIO,
) -> List[dict]:
    """
    Возвращает список вопросов.

    Args:
        categories: список категорий ('math', 'physics', 'russian', 'literature').
                    None — все категории.
        count: сколько вопросов вернуть. None — все.
        shuffle: перемешать вопросы.
        source: откуда брать вопросы:

                * ``auto`` (по умолчанию) — кеш «Решу ЕГЭ», если он есть,
                  иначе встроенный банк;
                * ``own`` — только свой банк (встроенный + ``extra_questions``
                  движка), работает без сети; ``builtin`` — его алиас;
                * ``sdamgia`` — только кеш «Решу ЕГЭ» (без кеша — пусто);
                * ``own+sdamgia`` — оба источника в одной капче, пропорция
                  задаётся ``mixed_ratio``.
        cache_dir: каталог кеша (по умолчанию ``~/.cache/kremle-detect``).
        allow_images: отдавать задания с рисунком (по умолчанию отбрасываются:
                      картинки грузятся с портала и могут не открыться).
        mixed_ratio: доля вопросов «Решу ЕГЭ» для ``own+sdamgia`` (0..1,
                      по умолчанию 0.5). Игнорируется остальными режимами.

    Returns:
        Список dict с ключами: q, opts, ans, category, source_kind
        (+ source — атрибуция у вопросов из «Решу ЕГЭ»).

    Пример:
        get_questions(['math'], count=5)                    # auto
        get_questions(['math'], count=5, source='own')      # без сети
        get_questions(count=15, source='own+sdamgia', mixed_ratio=0.3)
    """
    source = normalize_source(source)
    ratio = validate_mixed_ratio(mixed_ratio)

    cats = [c.lower() for c in (categories or ALL_CATEGORY_NAMES)]
    for cat in cats:
        if cat not in CATEGORIES:
            raise ValueError(
                f'Неизвестная категория: {cat!r}. '
                f'Доступные (строчными): {ALL_CATEGORY_NAMES}'
            )

    cached: List[dict] = []
    if source in ('auto', 'sdamgia', MIXED_SOURCE):
        cached = load_cached_questions(cats, cache_dir=cache_dir)
        if not cached and source == 'sdamgia':
            logger.warning(
                'Вопросы «Решу ЕГЭ» запрошены, но кеша нет — банк пуст. '
                'Запустите `kremle-detect questions sync`.'
            )
        elif not cached and source == 'auto':
            logger.info(
                'Кеша вопросов «Решу ЕГЭ» нет — используется встроенный банк. '
                'Для загрузки: `kremle-detect questions sync`.'
            )
        elif not cached and source == MIXED_SOURCE:
            logger.info(
                'Смешанный режим: кеша «Решу ЕГЭ» нет — челлендж целиком из '
                'своего банка. Для загрузки: `kremle-detect questions sync`.'
            )

    if not allow_images:
        cached = [q for q in cached if not q.get('images')]

    if source == MIXED_SOURCE:
        own = _builtin_pool(cats)
        if not allow_images:
            own = [q for q in own if not q.get('images')]
        return mix_questions(own, cached, count, ratio, shuffle=shuffle)

    pool: List[dict] = list(cached) if source != 'own' else []
    if pool:
        pool = _mark_source(pool, 'sdamgia')
    if not pool and source != 'sdamgia':
        pool = _mark_source(_builtin_pool(cats), 'own')

    if not allow_images:
        pool = [q for q in pool if not q.get('images')]

    if shuffle:
        random.shuffle(pool)

    if count is not None:
        pool = pool[:count]

    return pool


def questions_health(
    categories: Optional[Sequence[str]] = None,
    source: str = 'auto',
    cache_dir: Optional[str] = None,
    allow_images: bool = False,
    extra_questions: Optional[Sequence[dict]] = None,
    only_extra: bool = False,
    stale_after_hours: float = DEFAULT_STALE_CACHE_HOURS,
) -> Dict[str, object]:
    """
    Что health знает о вопросах: сколько их и насколько свеж кеш портала.

    Обычный health отвечает «процесс жив и хранилище отвечает» — и молчит о
    том, что кеш «Решу ЕГЭ» не обновлялся с прошлого месяца, а `sync` в cron
    тихо умер. Здесь это видно: ``stale=True`` и ``reason``.

    Args:
        categories: категории, из которых берутся вопросы.
        source: режим источника (``auto``/``own``/``sdamgia``/``own+sdamgia``).
        cache_dir: каталог кеша (None — тот же, что у движка).
        allow_images: считать ли задания с рисунком.
        extra_questions: свои вопросы движка — они тоже часть банка.
        only_extra: движок настроен только на свои вопросы.
        stale_after_hours: через сколько часов кеш считается устаревшим.

    Returns:
        Словарь для health: ``source``, ``count``, ``own``, ``cached``,
        ``categories``, ``age_hours``, ``stale``, ``stale_after_hours``,
        ``reason`` (``None``/``no_cache``/``stale_cache``).

        ``count`` — размер банка до ротации и ограничения числа заданий: повторы
        (с учётом регистра, пробелов и перестановки вариантов) схлопнуты,
        картинки отфильтрованы так же, как у движка. ``own`` и ``cached`` —
        информационные поля по источникам, без дедупликации.

    Пример:
        health = questions_health(['math'], source='own+sdamgia')
        if health['reason'] == 'stale_cache':
            ...  # cron не обновил кеш
    """
    source = normalize_source(source)
    cats = [c.lower() for c in (categories or ALL_CATEGORY_NAMES)]
    extra = [dict(q) for q in (extra_questions or [])]
    if not allow_images:
        # Тот же фильтр, что в CaptchaEngine._create_challenge: рисунок из
        # extra_questions без questions_images в капчу не попадает.
        extra = [q for q in extra if not q.get('images')]

    builtin = _builtin_pool(cats)
    if not allow_images:
        builtin = [q for q in builtin if not q.get('images')]
    own_count = len(builtin) + len(extra)

    cached: List[dict] = []
    ages: List[float] = []
    missing: List[str] = []
    uses_cache = source in ('auto', 'sdamgia', MIXED_SOURCE) and not only_extra
    if uses_cache:
        cached = load_cached_questions(cats, cache_dir=cache_dir)
        if not allow_images:
            cached = [q for q in cached if not q.get('images')]
        for cat in cats:
            age = cache_age(cat, cache_dir=cache_dir)
            if age is None:
                missing.append(cat)
            else:
                ages.append(age)

    # Возраст — по самому старому кешу: если обновилась половина категорий,
    # синхронизация всё равно сломана.
    age_hours: Optional[float] = None
    if ages:
        age_hours = round(max(ages) / 3600.0, 2)

    stale = age_hours is not None and age_hours > stale_after_hours
    reason: Optional[str] = None
    if uses_cache and stale:
        reason = 'stale_cache'
    elif uses_cache and not ages and source in ('sdamgia', MIXED_SOURCE):
        # В auto пустой кеш — штатный режим (работает встроенный банк),
        # а в sdamgia/own+sdamgia это потеря половины банка.
        reason = 'no_cache'

    # count — тот же набор, что движок собирает перед ротацией и ограничением
    # размера (CaptchaEngine._create_challenge): задания источника, затем
    # отфильтрованные extra_questions (кроме sdamgia), затем схлопывание дублей.
    # Импорт здесь: captcha.py импортирует этот модуль, а дедуп один на оба.
    from ..captcha import _dedupe_questions

    if only_extra:
        pool = list(extra)
    else:
        if source == 'sdamgia':
            base = list(cached)
        elif source == 'auto':
            base = list(cached) or builtin
        elif source == 'own':
            base = builtin
        else:
            base = builtin + cached
        pool = base if source == "sdamgia" else base + extra
    count = len(_dedupe_questions(pool))

    return {
        'source': source,
        'count': count,
        'own': len(extra) if only_extra else own_count,
        'cached': len(cached),
        'categories': cats,
        'age_hours': age_hours,
        'stale': bool(stale),
        'stale_after_hours': stale_after_hours,
        'missing_cache': missing,
        'reason': reason,
    }


def question_sources(questions: Sequence[dict]) -> List[dict]:
    """
    Уникальные источники вопросов — для подписи «Задания: РешуЕГЭ» в UI.

    Пример:
        question_sources(challenge.questions)
        # → [{'name': 'РешуЕГЭ', 'url': 'https://sdamgia.ru/', 'author': '...'}]
    """
    seen = set()
    result: List[dict] = []
    for q in questions:
        src = q.get('source')
        if not isinstance(src, dict):
            continue
        key = (src.get('name'), src.get('url'))
        if key in seen:
            continue
        seen.add(key)
        result.append({
            'name': src.get('name', ''),
            'url': src.get('url', ''),
            'author': src.get('author', ''),
        })
    return result


def attribution_text(questions: Sequence[dict]) -> str:
    """Готовая строка атрибуции для шаблона капчи."""
    names = set()
    for question in questions:
        source = question.get('source')
        if isinstance(source, dict):
            name = source.get('name')
            if isinstance(name, str) and name:
                names.add(name)
    if not names:
        return ''
    return 'Задания: ' + ', '.join(sorted(names))
