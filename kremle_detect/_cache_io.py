"""Публикация файлов кеша при параллельной синхронизации."""

import os
import sys
import tempfile
from contextlib import contextmanager, suppress
from typing import Iterator


@contextmanager
def staged_file(path: str, data: bytes) -> Iterator[str]:
    """Отдельный файл на той же ФС. Закрываем до replace для Windows."""
    tmp = tempfile.NamedTemporaryFile(dir=os.path.dirname(path), suffix='.tmp', delete=False)
    try:
        with tmp:
            tmp.write(data)
        yield tmp.name
    finally:
        with suppress(FileNotFoundError):
            os.unlink(tmp.name)


@contextmanager
def image_write_lock(directory: str) -> Iterator[None]:
    """Сериализуем только две замены. Закрытие файла освобождает блокировку."""
    with open(os.path.join(os.path.dirname(directory), '.images.lock'), 'a+b') as handle:
        if sys.platform == 'win32':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
