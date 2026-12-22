#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Нагрузочный смоук: сколько запросов в секунду и какая задержка.

Запуск (нужен поднятый демо-сервер: `kremle-detect serve`):

    python scripts/loadtest.py                     # 200 запросов, 20 потоков
    python scripts/loadtest.py -n 2000 -c 50
    python scripts/loadtest.py --url http://host:8000 --endpoint verify

Хранилище задаётся **у сервера**, а не у скрипта: демо берёт его из
``KREMLE_REDIS_URL``. Один прогон = одно хранилище, поэтому память и Redis
сравниваются двумя запусками:

    KREMLE_DEMO_LOADTEST=1 kremle-detect serve --port 8000 &            # память
    python scripts/loadtest.py --json-out memory.json

    KREMLE_DEMO_LOADTEST=1 KREMLE_REDIS_URL=redis://localhost:6379/0 kremle-detect serve --port 8001 &
    python scripts/loadtest.py --url http://127.0.0.1:8001 --json-out redis.json

В CI оба прогона делаются подряд (джоб ``loadtest``, сервис Redis), поэтому
цифры «на памяти» и «на Redis» лежат в одном summary и их видно рядом.

Что измеряет:
    * обычный запрос (не-Яндекс UA) — «горячий путь» через гард;
    * запрос с Яндекс-UA — создание челленджа + 403;
    * полный цикл капчи: GET /kremle/challenge → POST /kremle/verify.

Зависимостей, кроме стандартной библиотеки, нет. Числа — для одного процесса
на песочнице; на реальном Redis и воркере будут другими, важен порядок.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, List

YANDEX_UA = 'Mozilla/5.0 (Windows NT 10.0) YaBrowser/24.1 Yowser/2.5 Safari/537.36'
NORMAL_UA = 'Mozilla/5.0 (Windows NT 10.0) Chrome/120.0 Safari/537.36'


@dataclass
class Stats:
    """Результаты одного прогона."""

    name: str
    latencies: List[float] = field(default_factory=list)
    errors: int = 0
    outcomes: dict = field(default_factory=dict)
    statuses: dict = field(default_factory=dict)
    wall_time: float = 0.0

    def add(self, seconds: float, status: int) -> None:
        self.latencies.append(seconds)
        self.statuses[status] = self.statuses.get(status, 0) + 1

    @property
    def count(self) -> int:
        return len(self.latencies)

    def percentile(self, p: float) -> float:
        if not self.latencies:
            return 0.0
        ordered = sorted(self.latencies)
        index = min(int(len(ordered) * p), len(ordered) - 1)
        return ordered[index]

    def report(self) -> str:
        rps = self.count / self.wall_time if self.wall_time else 0.0
        statuses = ', '.join(f'{k}:{v}' for k, v in sorted(self.statuses.items()))
        return (
            f'{self.name}\n'
            f'  запросов: {self.count}  за {self.wall_time:.2f} с  →  {rps:.0f} rps\n'
            f'  ошибок:   {self.errors}\n'
            f'  исходы: {self.outcomes}\n'
            f'  статусы:  {statuses}\n'
            f'  задержка: p50 {self.percentile(0.5) * 1000:.1f} ms · '
            f'p95 {self.percentile(0.95) * 1000:.1f} ms · '
            f'max {max(self.latencies, default=0) * 1000:.1f} ms\n'
            f'  среднее:  {statistics.mean(self.latencies) * 1000:.1f} ms'
            if self.latencies else f'{self.name}: нет данных'
        )


def http(method: str, url: str, *, data: dict = None, headers: dict = None,
         timeout: float = 10.0) -> tuple:
    """Возвращает (статус, тело). Ошибки сети → (0, текст ошибки)."""
    body = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    if body is not None:
        request.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # noqa: BLE001 — нагрузочный смоук не должен падать
        return 0, str(exc).encode()


def classify(status: int, expected: int = 200) -> str:
    if status == 0:
        return 'network'
    if status == 429:
        return 'rate_limited'
    return 'ok' if status == expected else 'unexpected_status'


def run_workers(name: str, count: int, concurrency: int, action: Callable) -> Stats:
    """Изменяем счётчики только в потоке, собирающем результаты."""
    stats = Stats(name)

    def task(_):
        started = time.perf_counter()
        try:
            response = action()
            if isinstance(response, tuple):
                status, outcome = response
            else:
                status, outcome = response, classify(response)
        except Exception:
            status, outcome = 0, 'client_error'
        return time.perf_counter() - started, status, outcome

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for elapsed, status, outcome in pool.map(task, range(count)):
            stats.add(elapsed, status)
            stats.outcomes[outcome] = stats.outcomes.get(outcome, 0) + 1
            if outcome not in ('ok', 'evaluated'):
                stats.errors += 1
    stats.wall_time = time.perf_counter() - started
    return stats


def scenario_normal(base: str) -> Callable[[], int]:
    url = f'{base}/'
    def action() -> int:
        return http('GET', url, headers={'User-Agent': NORMAL_UA})[0]
    return action


def scenario_yandex(base: str) -> Callable[[], tuple]:
    """Яндекс-UA: челлендж создаётся, клиент получает 403 JSON."""
    url = f'{base}/api/me'
    def action() -> tuple:
        status, _ = http('GET', url, headers={
            'User-Agent': YANDEX_UA, 'Accept': 'application/json',
        })
        return status, classify(status, 403)
    return action


def scenario_full_captcha(base: str) -> Callable[[], tuple]:
    """Полный цикл: challenge → verify (ответы угадываем — нам важна цена пути)."""
    challenge_url = f'{base}/kremle/challenge'
    verify_url = f'{base}/kremle/verify'

    def action() -> tuple:
        status, raw = http('GET', challenge_url, headers={
            'User-Agent': YANDEX_UA, 'Accept': 'application/json',
        })
        if status != 200:
            return status, classify(status)
        try:
            payload = json.loads(raw)
            answers = {
                str(i): random.randrange(len(q['opts']))
                for i, q in enumerate(payload['questions'])
            }
            token = payload['token']
            if not answers or not token:
                return status, 'invalid_response'
        except (ValueError, KeyError, TypeError):
            return status, 'invalid_response'
        status, raw = http('POST', verify_url, data={
            'token': token, 'answers': answers,
        }, headers={'User-Agent': YANDEX_UA})
        if status != 200:
            return status, classify(status)
        try:
            result = json.loads(raw)
        except ValueError:
            return status, 'invalid_response'
        if not isinstance(result, dict):
            return status, 'invalid_response'
        if result.get('error') == 'rate_limited':
            return status, 'rate_limited'
        if (result.get('error') or not isinstance(result.get('passed'), bool)
                or type(result.get('total')) is not int or result['total'] != len(answers)
                or type(result.get('errors')) is not int
                or not 0 <= result['errors'] <= len(answers)):
            return status, 'invalid_response'
        return status, 'evaluated'

    return action


SCENARIOS = {
    'normal': scenario_normal,
    'yandex': scenario_yandex,
    'verify': scenario_full_captcha,
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-n', '--requests', type=int, default=200,
                        help='Запросов на сценарий (по умолч. 200)')
    parser.add_argument('-c', '--concurrency', type=int, default=20,
                        help='Потоков (по умолч. 20)')
    parser.add_argument('--url', default='http://127.0.0.1:8000', help='База демо-сервера')
    parser.add_argument('--endpoint', choices=['all', *SCENARIOS], default='all')
    parser.add_argument('--json-out', default=None,
                        help='Записать сводку в JSON (для CI-артефакта и summary)')
    parser.add_argument('--label', default=None,
                        help='Пометка хранилища в отчёте (memory / redis и т.п.)')
    parser.add_argument('--health-timeout', type=float, default=30.0,
                        help='Сколько секунд ждать /kremle/health (по умолч. 30)')
    args = parser.parse_args(argv)

    # Сервер мог подниматься дольше, чем ждал CI: сначала убеждаемся, что он
    # вообще отвечает, иначе весь прогон превращается в 300 сетевых ошибок.
    health_url = f'{args.url}/kremle/health'
    deadline = time.time() + args.health_timeout
    while True:
        status, _ = http('GET', health_url, timeout=5.0)
        if status in (200, 401, 503):   # 401 — опс-роуты закрыты токеном
            break
        if time.time() >= deadline:
            print(f'сервер {args.url} не отвечает: /kremle/health → {status or "нет связи"}',
                  file=sys.stderr)
            return 2
        time.sleep(0.5)

    if args.label:
        print(f'хранилище: {args.label}')

    names = list(SCENARIOS) if args.endpoint == 'all' else [args.endpoint]
    failed = False
    summary = {}

    for name in names:
        stats = run_workers(
            f'[{name}]', args.requests, args.concurrency, SCENARIOS[name](args.url),
        )
        print(stats.report())
        summary[name] = {
            'count': stats.count,
            'errors': stats.errors,
            'statuses': stats.statuses,
            'outcomes': stats.outcomes,
            'rps': round(stats.count / stats.wall_time, 1) if stats.wall_time else 0.0,
            'p50_ms': round(stats.percentile(0.5) * 1000, 1),
            'p95_ms': round(stats.percentile(0.95) * 1000, 1),
            'max_ms': round(max(stats.latencies, default=0.0) * 1000, 1),
        }
        if stats.errors:
            failed = True

    if args.json_out:
        with open(args.json_out, 'w', encoding='utf-8') as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

    print('\nПорядок величин ожидаем: память-хранилище — тысячи rps, '
          'Redis по сети — сотни. Если p95 выше ~100 ms на 20 потоках, '
          'смотрите хранилище и размер пула воркеров.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
