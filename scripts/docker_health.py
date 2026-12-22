"""Проверка демо из контейнера. Код возврата — единственный вывод."""

import os
from http.client import HTTPConnection, HTTPException


def healthy() -> bool:
    token = os.environ.get('KREMLE_OPS_TOKEN', '').strip()
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    connection = HTTPConnection('127.0.0.1', 8000, timeout=2)
    try:
        connection.request('GET', '/kremle/health', headers=headers)
        return connection.getresponse().status == 200
    except (HTTPException, OSError, ValueError):
        return False
    finally:
        connection.close()


if __name__ == '__main__':
    raise SystemExit(0 if healthy() else 1)
