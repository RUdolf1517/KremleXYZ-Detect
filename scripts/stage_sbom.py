"""Stage only complete CycloneDX reports from successful generator runs."""

import json
import shutil
import sys
from pathlib import Path


def stage(source: Path, dist: Path) -> bool:
    target = dist / source.name
    target.unlink(missing_ok=True)
    try:
        data = json.loads(source.read_text(encoding='utf-8'))
        root = data['metadata']['component']
        components = data['components']
        if (data['bomFormat'] != 'CycloneDX'
                or not all(isinstance(value, str) and value.strip()
                           for value in (data['specVersion'], root['name'], root['version']))
                or not isinstance(components, list) or not components
                or not all(isinstance(c, dict) and c.get('name') and c.get('type') for c in components)):
            raise ValueError('incomplete CycloneDX report')
        shutil.copyfile(source, target)
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        target.unlink(missing_ok=True)
        print(f'::warning title=SBOM::{source.name} omitted ({exc})')
        return False
    print(f'{target}: {len(components)} components')
    return True


if __name__ == '__main__':
    for report in sys.argv[1:]:
        stage(Path(report), Path('dist'))
