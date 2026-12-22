"""Проверка публикации edge без доступа к GitHub и реестру."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'promote-edge.sh'


@pytest.mark.skipif(not shutil.which('bash'), reason='Скрипт CI требует Bash')
def test_only_current_main_promotes_edge(tmp_path):
    # Две сборки завершаются в обратном порядке, затем старую запускают повторно.
    for name, body in {
        'gh': 'echo current; exit "$API_STATUS"',
        'docker': 'echo "$*" >> published',
    }.items():
        tool = tmp_path / name
        tool.write_text('#!/bin/sh\n' + body + '\n')
        tool.chmod(0o755)

    def publish(sha, api_status=0):
        env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
                   GITHUB_REPOSITORY='owner/repo', GITHUB_SHA=sha, IMAGE='registry/image',
                   DIGEST=f'sha256:{sha}', API_STATUS=str(api_status))
        return subprocess.run(['bash', str(SCRIPT)], cwd=tmp_path, env=env, check=False)

    assert publish('current').returncode == 0
    assert publish('old').returncode == 0
    assert publish('old').returncode == 0
    assert publish('current', api_status=1).returncode != 0
    assert (tmp_path / 'published').read_text().splitlines() == [
        'buildx imagetools create --tag registry/image:edge registry/image@sha256:current',
    ]
