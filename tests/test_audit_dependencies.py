"""Проверка сводки аудита без доступа к реестрам."""

import json
from subprocess import CompletedProcess

from scripts import audit_dependencies


def test_audit_summary(monkeypatch, tmp_path):
    summary = tmp_path / 'summary'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    calls = []

    def run(cmd, cwd, **kwargs):
        calls.append((cwd, cmd[0]))
        if cwd == '.':
            assert cmd[-1] == 'requirements.txt'
            return CompletedProcess(cmd, 0, '{"dependencies":[{"vulns":[]}]}')
        if cwd == 'kremle-react':
            return CompletedProcess(cmd, 1, '{"error":"network"}')
        counts = {'total': 2, 'high': 1, 'critical': 0}
        return CompletedProcess(cmd, 1, json.dumps({'metadata': {'vulnerabilities': counts}}))

    monkeypatch.setattr(audit_dependencies.subprocess, 'run', run)
    assert audit_dependencies.main('requirements.txt') == 1
    assert calls == [('.', 'pip-audit'), ('kremle-react', 'npm'), ('kremle-widget', 'npm')]
    report = summary.read_text(encoding='utf-8')
    assert 'Python | Найдено уязвимостей: 0' in report
    assert 'kremle-react | Ошибка проверки' in report
    assert 'kremle-widget | Найдено уязвимостей: 2' in report
