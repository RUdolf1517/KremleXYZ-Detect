"""Изоляция результатов, проверка записей и доступность банка."""

from copy import deepcopy

import pytest

from kremle_detect import CaptchaEngine, get_questions, validate_questions
from kremle_detect.questions import questions_health, read_cache, write_cache

VALID = {'q': 'Чему равно 2 + 2?', 'opts': ['4', '5'], 'ans': 0}


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv('KREMLE_CACHE_DIR', str(tmp_path))


@pytest.mark.parametrize('bad,field', [
    ({'opts': ['a', '  ']}, 'opts'),
    ({'opts': ['a b', ' a  b ']}, 'opts'),
    ({'opts': ['1', 1]}, 'opts'),
    ({'opts': ['a', None]}, 'opts'),
    ({'ans': True}, 'ans'),
    ({'ans': False}, 'ans'),
])
def test_validate_before_challenge(bad, field):
    with pytest.raises(ValueError, match=f'#1.*{field}'):
        CaptchaEngine(secret='test', extra_questions=[VALID, {**VALID, **bad}])


def test_differences_in_stress_and_digits_are_meaningful():
    validate_questions([dict(VALID, opts=['звонИт', 'звОнит', '1', '01'])])


def test_builtin_isolation():
    before = get_questions(['math'], source='own', shuffle=False)
    expected = deepcopy(before)
    before[0]['opts'].clear()
    before[0]['source_kind'] = 'edited'
    assert get_questions(['math'], source='own', shuffle=False) == expected


def test_cache_isolation_without_reopening(monkeypatch):
    item = dict(VALID, source={'name': 'bank'}, images=[{'url': '/1.png'}])
    write_cache('math', [item])
    first = get_questions(['math'], source='sdamgia', allow_images=True)
    first[0]['opts'].clear()
    first[0]['images'][0]['url'] = '/2.png'
    first[0]['source']['name'] = 'edited'
    first[0]['source_kind'] = 'own'
    read_cache('math')['questions'][0]['opts'].clear()
    with monkeypatch.context() as patch:
        patch.setattr('builtins.open', lambda *args, **kw: pytest.fail('cache reopened'))
        assert read_cache('math')['questions'] == [item]
        assert get_questions(['math'], source='auto', allow_images=True) == [
            dict(item, source_kind='sdamgia')
        ]


def test_partial_and_invalid_cache(caplog):
    bad = [None, {'q': 'Incomplete'}, dict(VALID, ans=2), dict(VALID, ans=True),
           dict(VALID, images=7), dict(VALID, images=[{}]), dict(VALID, source={'name': []})]
    write_cache('math', bad + [VALID])
    assert get_questions(['math']) == [dict(VALID, source_kind='sdamgia')]
    assert questions_health(['math'], source='auto')['count'] == 1
    assert questions_health(['math'], source='sdamgia')['cached'] == 1
    assert caplog.text.count('запись пропущена') == len(bad)
    write_cache('math', bad)
    assert questions_health(['math'], source='sdamgia')['count'] == 0
    assert get_questions(['math'], source='sdamgia') == []
    assert get_questions(['math'], shuffle=False) == get_questions(['math'], source='own', shuffle=False)


def test_all_russian_questions_available():
    engine = CaptchaEngine(secret='test', categories=['russian'], questions_source='own', question_count=15)
    questions = engine.create_challenge().questions
    assert len({q['q'] for q in questions}) == 15


def test_dedupe_respects_pictures_and_option_sets():
    first = dict(VALID, images=[{'url': '/1.png'}])
    pool = [first, dict(first, opts=['5', '4'], ans=1), dict(first, opts=['4', '6']),
            dict(first, images=[{'url': '/2.png'}])]
    engine = CaptchaEngine(secret='test', only_extra=True, extra_questions=pool,
                           questions_images=True, question_count=4)
    assert len(engine.create_challenge().questions) == 3


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_empty_bank_and_recovery(framework):
    pytest.importorskip(framework)
    params = dict(secret='test', questions_source='sdamgia', categories=['math'])
    if framework == 'flask':
        from flask import Flask

        from kremle_detect.integrations.flask_ext import KremleFlask
        app = Flask(__name__)
        app.secret_key = 'test'
        KremleFlask(app, **params)
        client = app.test_client()
    else:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from kremle_detect.integrations.fastapi_ext import KremleFastAPI
        app = FastAPI()
        KremleFastAPI(app, **params)
        client = TestClient(app)

    with client:
        path = '/kremle/challenge'
        headers = {'Accept': 'application/json'}
        response = client.get(path, headers=headers)
        assert response.status_code == 503
        assert response.headers['Cache-Control'].startswith('no-store')
        assert (response.get_json() if framework == 'flask' else response.json()) == {'error': 'no_questions'}
        html = client.get(path, headers={'Accept': 'text/html'})
        assert html.status_code == 503
        assert 'временно недоступна' in html.text
        write_cache('math', [VALID])
        response = client.get(path, headers=headers)
        assert response.status_code == 200
        assert (response.get_json() if framework == 'flask' else response.json())['questions']
