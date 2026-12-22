import json
from pathlib import Path

import pytest

from scripts.stage_sbom import stage

WORKFLOW = (Path(__file__).parents[1] / '.github/workflows/release.yml').read_text(encoding='utf-8')


@pytest.mark.parametrize('bad', ['', '{', '{}', 'null', '[]', '{"metadata":{"component":{}}}'])
def test_optional_reports(tmp_path, bad):
    dist = tmp_path / 'dist'
    dist.mkdir()
    report = tmp_path / 'sbom-python.cdx.json'
    report.write_text(json.dumps({
        'bomFormat': 'CycloneDX', 'specVersion': '1.6',
        'metadata': {'component': {'name': 'demo', 'version': '1'}},
        'components': [{'type': 'library', 'name': 'dep'}],
    }))
    assert stage(report, dist)
    assert (dist / report.name).read_bytes() == report.read_bytes()
    report.write_text(bad)
    assert not stage(report, dist)
    assert not list(dist.iterdir())


def test_release_guards():
    assert 'dry_run:' in WORKFLOW and 'type: boolean' in WORKFLOW and 'default: true' in WORKFLOW
    for job in ['pypi', 'npm', 'github-release']:
        condition = WORKFLOW.split(f'\n  {job}:')[1].split('    if: ')[1].splitlines()[0]
        assert "startsWith(github.ref, 'refs/tags/v') && !inputs.dry_run" in condition
        assert '||' not in condition
    assert 'dist/* --clobber' not in WORKFLOW
    assert WORKFLOW.count('"$GITHUB_REF_NAME" "${assets[@]}"') == 2
