"""Независимые результаты аудита для сводки CI. Задание остаётся рекомендательным."""

import json
import os
import subprocess
import sys
from pathlib import Path


def audit(name, command, cwd='.'):
    try:
        result = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE, text=True, check=False)
        print(result.stdout)
        report = json.loads(result.stdout)
        if name == 'Python':
            deps = report['dependencies']
            if not deps or any('skip_reason' in dep for dep in deps):
                raise ValueError('проверены не все зависимости Python')
            count = sum(len(dep['vulns']) for dep in deps)
            findings = count > 0
        else:
            counts = report['metadata']['vulnerabilities']
            count = counts['total']
            findings = counts['high'] + counts['critical'] > 0
        if result.returncode != int(findings):
            raise ValueError(f'неожиданный код выхода {result.returncode}')
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f'::error title={name}::Ошибка запуска или отчёта аудита: {exc}')
        return 'Ошибка проверки', False

    return f'Найдено уязвимостей: {count}', not findings


def main(requirements):
    checks = [
        ('Python', ['pip-audit', '--strict', '--no-deps', '--disable-pip',
                    '--format=json', '-r', requirements], '.'),
        *((package, ['npm', 'audit', '--json', '--audit-level=high'], package)
          for package in ('kremle-react', 'kremle-widget')),
    ]
    failed = False
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as summary:
        print('### Аудит зависимостей\n\n| Пакет | Результат |\n|---|---|', file=summary)
        for name, command, cwd in checks:
            print(f'::group::{name}')
            message, ok = audit(name, command, cwd)
            print('::endgroup::')
            print(f'| {name} | {message} |', file=summary)
            failed |= not ok
    return int(failed)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
