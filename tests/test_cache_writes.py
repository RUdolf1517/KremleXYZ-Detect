import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from kremle_detect.images import read_image, store_image
from kremle_detect.questions.sdamgia import write_cache


def test_overlapping_question_writes(tmp_path, monkeypatch):
    barrier = Barrier(2)
    replace = os.replace

    def publish(src, dest):
        barrier.wait(timeout=5)
        replace(src, dest)

    monkeypatch.setattr(os, 'replace', publish)
    with ThreadPoolExecutor(2) as pool:
        paths = list(pool.map(lambda i: write_cache('math', [{'i': i}], str(tmp_path)), range(2)))
    assert paths[0] == paths[1]
    assert json.loads(Path(paths[0]).read_text('utf-8'))['questions'] in ([{'i': 0}], [{'i': 1}])
    assert not list(tmp_path.rglob('*.tmp'))


def test_overlapping_images(tmp_path):
    barrier = Barrier(2)
    images = {b'GIF89a1': 'image/gif', b'\x89PNG\r\n\x1a\n2': 'image/png'}

    def publish(data):
        for _ in range(10):
            barrier.wait(timeout=5)
            entry = store_image('same', data, images[data], str(tmp_path))
        return entry['key']

    with ThreadPoolExecutor(2) as pool:
        key, other = pool.map(publish, images)
    assert key == other
    result = read_image(key, str(tmp_path))
    meta = json.loads((tmp_path / 'images' / f'{key}.json').read_text('utf-8'))
    assert meta['size'] == len(result['bytes'])
    assert meta['content_type'] == images[result['bytes']]
    assert result['url'] == 'same'
    assert result['content_type'] == images[result['bytes']]
    assert not list(tmp_path.rglob('*.tmp'))


def test_failed_image_publish(tmp_path, monkeypatch):
    entry = store_image('same', b'GIF89a1', 'image/gif', str(tmp_path))
    replace = os.replace

    def fail_metadata(src, dest):
        if dest != entry['path']:
            raise OSError('metadata')
        replace(src, dest)

    monkeypatch.setattr(os, 'replace', fail_metadata)
    with pytest.raises(OSError, match='metadata'):
        store_image('same', b'\x89PNG\r\n\x1a\n2', 'image/png', str(tmp_path))
    assert read_image(entry['key'], str(tmp_path))['content_type'] == 'image/png'
    assert not list(tmp_path.rglob('*.tmp'))
