# -*- coding: utf-8 -*-
"""Тесты провайдера вопросов «Решу ЕГЭ»: разбор, кеш, атрибуция, fallback."""

import json
import time

import pytest

from kremle_detect import CaptchaEngine, get_questions, validate_questions
from kremle_detect.questions import sdamgia
from kremle_detect.questions.sdamgia import (
    PROBE_WINDOW, SOURCE, build_distractors, build_question, cache_age, cache_path,
    discover_problem_ids, fetch_questions, load_cached_questions, parse_problem_html,
    parse_problem_ids, read_cache, sync, variant_hrefs, write_cache,
)


class TestParseProblemHtml:
    def test_condition_and_answer(self, sdamgia_html):
        parsed = parse_problem_html(sdamgia_html)
        assert parsed is not None
        assert 'На экзамен вынесено 60 вопросов' in parsed['condition']
        assert 'Решением' not in parsed['condition']   # второе pbody — решение
        assert parsed['answer'] == '0,95'

    def test_only_first_pbody_is_condition(self, sdamgia_html):
        parsed = parse_problem_html(sdamgia_html)
        assert 'Андрей выучил 60 − 3 = 57' not in parsed['condition']

    def test_condition_nested_in_nobreak(self):
        # Актуальная разметка портала: условие лежит в div.pbody внутри
        # div.nobreak, а решение — прямой потомок с id="sol...".
        html = (
            '<div class="prob_maindiv">'
            '<div class="nobreak"><div class="pbody" id="body1">Условие задачи</div></div>'
            '<div class="solution" class="pbody" id="sol1">Решение. Подробно.</div>'
            '<div class="answer">Ответ: 42</div>'
            '</div>'
        )
        parsed = parse_problem_html(html)
        assert parsed is not None
        assert parsed['condition'] == 'Условие задачи'
        assert 'Решение' not in parsed['condition']

    def test_garbage_html(self):
        assert parse_problem_html('<html><body>ничего</body></html>') is None

    def test_missing_answer(self):
        html = '<div class="prob_maindiv"><div class="pbody">Условие</div></div>'
        assert parse_problem_html(html) is None

    def test_whitespace_collapsed(self):
        html = ('<div class="prob_maindiv"><div class="pbody">Много\n\n   пробелов'
                '</div><div class="answer">Ответ:  42</div></div>')
        parsed = parse_problem_html(html)
        assert parsed['condition'] == 'Много пробелов'
        assert parsed['answer'] == '42'


class TestImages:
    def test_parser_collects_images(self, sdamgia_html_with_image):
        parsed = parse_problem_html(sdamgia_html_with_image, base_url='https://math-ege.sdamgia.ru')
        assert [i['url'] for i in parsed['images']] == [
            'https://math-ege.sdamgia.ru/img/graph.png',
            'https://cdn.example.test/extra.png',
        ]
        assert parsed['images'][0]['alt'] == 'график'

    def test_absolute_urls_kept(self, sdamgia_html_with_image):
        parsed = parse_problem_html(sdamgia_html_with_image)
        assert parsed['images'][1]['url'] == 'https://cdn.example.test/extra.png'

    def test_no_images(self, sdamgia_html):
        assert parse_problem_html(sdamgia_html)['images'] == []

    def test_relative_image_urls_resolved_by_standard_rules(self):
        # //host/path, /path, path, абсолютные и data: — по стандартным правилам URL
        html = (
            '<div class="prob_maindiv"><div class="pbody">Условие'
            '<img src="//cdn.example.test/a.png" alt="">'
            '<img src="/img/b.png" alt="">'
            '<img src="img/c.png" alt="">'
            '<img src="https://cdn.example.test/d.png" alt="">'
            '<img src="data:image/png;base64,AAAA" alt="">'
            '</div><div class="answer">Ответ: 1</div></div>'
        )
        parsed = parse_problem_html(html, base_url='https://example.invalid')
        assert [i['url'] for i in parsed['images']] == [
            'https://cdn.example.test/a.png',
            'https://example.invalid/img/b.png',
            'https://example.invalid/img/c.png',
            'https://cdn.example.test/d.png',
            'data:image/png;base64,AAAA',
        ]

    def test_malformed_image_url_skips_task(self):
        html = (
            '<div class="prob_maindiv"><div class="pbody">Условие'
            '<img src="//[bad" alt=""></div>'
            '<div class="answer">Ответ: 1</div></div>'
        )
        assert parse_problem_html(html, base_url='https://x.test') is None

    def test_malformed_image_url_does_not_stop_fetch(self, sdamgia_html):
        bad = (
            '<div class="prob_maindiv"><div class="pbody">Условие'
            '<img src="//[bad" alt=""></div>'
            '<div class="answer">Ответ: 1</div></div>'
        )
        pages = {'1': bad, '2': sdamgia_html}
        questions = fetch_questions(
            'math', limit=1, problem_ids=['1', '2'],
            get=lambda url: pages[url.rsplit('=', 1)[1]], allow_images=True,
        )
        assert [q['problem_id'] for q in questions] == ['2']

    def test_condition_images_nested_in_nobreak(self):
        html = (
            '<div class="prob_maindiv">'
            '<div class="nobreak"><div class="pbody" id="body1">'
            'График <img src="/img/graph.png" alt="график">'
            '</div></div>'
            '<div id="sol1" class="pbody">Решение.</div>'
            '<div class="answer">Ответ: 1</div>'
            '</div>'
        )
        parsed = parse_problem_html(html, base_url='https://x.test')
        assert [i['url'] for i in parsed['images']] == ['https://x.test/img/graph.png']

    def test_task_with_image_skipped_by_default(self, sdamgia_html_with_image):
        parsed = parse_problem_html(sdamgia_html_with_image, base_url='https://x.test')
        assert build_question(parsed, 'math', '1', 'https://x.test') is None

    def test_task_with_image_allowed(self, sdamgia_html_with_image):
        parsed = parse_problem_html(sdamgia_html_with_image, base_url='https://x.test')
        question = build_question(
            parsed, 'math', '1', 'https://x.test', allow_images=True,
        )
        assert question is not None
        assert len(question['images']) == 2
        assert question['q'].startswith('На рисунке изображён график')

    def test_fetch_honours_allow_images(self, sdamgia_html_with_image):
        def get(url):
            return sdamgia_html_with_image

        assert fetch_questions('math', limit=1, problem_ids=['1'], get=get) == []
        kept = fetch_questions(
            'math', limit=1, problem_ids=['1'], get=get, allow_images=True,
        )
        assert len(kept) == 1 and kept[0]['images']

    def test_sync_keeps_images_with_flag(self, tmp_path, sdamgia_html_with_image):
        sync(['math'], limit=1, cache_dir=str(tmp_path), problem_ids=['1'],
             get=lambda url: sdamgia_html_with_image, allow_images=True)
        cached = read_cache('math', str(tmp_path))['questions'][0]
        assert cached['images'][0]['url'].endswith('/img/graph.png')


class TestDistractors:
    def test_numeric_with_comma(self):
        distractors = build_distractors('0,95')
        assert distrators_ok(distractors, '0,95')

    def test_integer(self):
        optional = build_distractors('42')
        assert optional is not None and len(optional) == 3
        assert '42' not in optional

    def test_negative(self):
        optional = build_distractors('-3')
        assert optional is not None and len(set(optional)) == 3

    def test_text_answer_unsupported(self):
        """Текстовый ответ нельзя превратить в варианты — задание пропускаем."""
        assert build_distractors('Москва') is None

    def test_decimal_precision(self):
        distractors = build_distractors('0,5')
        assert distractors is not None
        assert all(',' in d for d in distractors)   # формат сохраняется


def distrators_ok(distractors, answer):
    return distractors is not None and len(distractors) == 3 and answer not in distractors


class TestBuildQuestion:
    def test_shape(self):
        question = build_question(
            {'condition': 'Сколько будет 2+2?', 'answer': '4'},
            category='math', problem_id='1001',
            base_url='https://math-ege.sdamgia.ru',
        )
        assert question is not None
        assert question['q'] == 'Сколько будет 2+2?'
        assert len(question['opts']) == 4
        assert question['opts'][question['ans']] == '4'
        assert question['problem_id'] == '1001'
        assert question['source']['name'] == 'РешуЕГЭ'
        assert question['source']['url'].endswith('/problem?id=1001')
        assert 'Гущин' in question['source']['author']

    def test_question_is_valid_for_engine(self):
        question = build_question(
            {'condition': 'Вопрос?', 'answer': '7'},
            category='math', problem_id='1', base_url='https://example.test',
        )
        validate_questions([question])   # не должно бросить

    def test_images_not_in_default_question(self, sdamgia_html):
        parsed = parse_problem_html(sdamgia_html)
        question = build_question(parsed, 'math', '1', 'https://x.test')
        assert 'images' not in question

    def test_too_long_condition_skipped(self):
        question = build_question(
            {'condition': 'а' * 500, 'answer': '4'},
            category='math', problem_id='1', base_url='https://example.test',
        )
        assert question is None

    def test_text_answer_skipped(self):
        assert build_question(
            {'condition': 'Город?', 'answer': 'Москва'},
            category='math', problem_id='1', base_url='https://example.test',
        ) is None

    def test_answer_index_matches_option(self):
        for _ in range(20):
            question = build_question(
                {'condition': 'Q?', 'answer': '12'},
                category='math', problem_id='1', base_url='https://example.test',
            )
            assert question['opts'][question['ans']] == '12'
            assert len(set(question['opts'])) == 4


class TestCache:
    def test_write_read(self, tmp_path):
        questions = [{'q': 'Q?', 'opts': ['a', 'b'], 'ans': 0, 'category': 'math'}]
        path = write_cache('math', questions, cache_dir=str(tmp_path))
        assert path == cache_path('math', str(tmp_path))

        data = read_cache('math', str(tmp_path))
        assert data['questions'] == questions
        assert data['source']['name'] == SOURCE['name']
        assert data['fetched_at'] <= time.time()

    def test_missing(self, tmp_path):
        assert read_cache('math', str(tmp_path)) is None
        assert cache_age('math', str(tmp_path)) is None

    def test_broken_json(self, tmp_path):
        path = cache_path('math', str(tmp_path))
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{ not json')
        assert read_cache('math', str(tmp_path)) is None

    def test_atomic_write_leaves_no_tmp(self, tmp_path):
        write_cache('math', [], cache_dir=str(tmp_path))
        leftovers = [p for p in tmp_path.iterdir() if p.name.endswith('.tmp')]
        assert leftovers == []

    def test_load_cached_questions(self, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=3)
        write_sdamgia_cache('physics', count=2)
        qs = load_cached_questions(['math', 'physics'], cache_dir=str(tmp_path))
        assert len(qs) == 5

    def test_stale_cache_still_used(self, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=2, fetched_at=time.time() - 400 * 86400)
        qs = load_cached_questions(['math'], cache_dir=str(tmp_path))
        assert len(qs) == 2   # лучше старые вопросы, чем пустой банк

    def test_env_cache_dir(self, monkeypatch, tmp_path):
        monkeypatch.setenv('KREMLE_CACHE_DIR', str(tmp_path / 'custom'))
        assert sdamgia.default_cache_dir().endswith('custom')


class TestFetch:
    def test_fetch_with_injected_get(self, sdamgia_html):
        calls = []

        def fake_get(url):
            calls.append(url)
            return sdamgia_html

        questions = fetch_questions('math', limit=2, problem_ids=['1001'], get=fake_get)
        assert len(questions) == 1
        assert calls == ['https://math-ege.sdamgia.ru/problem?id=1001']
        assert questions[0]['problem_id'] == '1001'

    def test_fetch_stops_at_limit(self, sdamgia_html):
        questions = fetch_questions(
            'math', limit=2, problem_ids=['1', '2', '3'], get=lambda url: sdamgia_html,
        )
        assert len(questions) == 2

    def test_network_error_skipped(self):
        def broken(url):
            from urllib.error import URLError
            raise URLError('offline')

        assert fetch_questions('math', limit=2, problem_ids=['1'], get=broken) == []

    def test_unknown_category(self):
        with pytest.raises(ValueError, match='Нет источника'):
            fetch_questions('chemistry', limit=1, get=lambda url: '')

    def test_zero_limit(self):
        assert fetch_questions('math', limit=0, get=lambda url: '') == []

    @pytest.mark.parametrize('category,host', [
        ('math', 'math-ege.sdamgia.ru'),
        ('physics', 'phys-ege.sdamgia.ru'),
        ('russian', 'rus-ege.sdamgia.ru'),
        ('literature', 'lit-ege.sdamgia.ru'),
    ])
    def test_every_category_has_seed_and_base_url(self, category, host, sdamgia_html):
        # Раньше SEED_PROBLEM_IDS ключевался поддоменами (phys/rus/lit), а
        # индексировался категориями — KeyError на всём, кроме math.
        requested = []

        def fake_get(url):
            requested.append(url)
            return sdamgia_html

        questions = fetch_questions(category, limit=1, get=fake_get)
        assert len(questions) == 1
        assert all(u.startswith(f'https://{host}/') for u in requested)

    def test_ids_from_general_api(self, sdamgia_html):
        """id в newapi/general — id варианта, задания берутся со страницы варианта."""
        general = json.dumps({'larinVariants': [{'id': 550, 'number': '550', 'href': '/BZWpu'}]})
        variant_html = ('<div><a href="/problem?id=1001">1</a>'
                        '<a href="/problem?id=1002">2</a></div>')
        requested = []

        def fake_get(url):
            requested.append(url)
            if url.endswith('/newapi/general'):
                return general
            if url.endswith('/BZWpu'):
                return variant_html
            return sdamgia_html

        fetch_questions('math', limit=2, get=fake_get)
        assert 'https://math-ege.sdamgia.ru/newapi/general' in requested
        assert 'https://math-ege.sdamgia.ru/BZWpu' in requested
        assert [u for u in requested if 'problem?id=' in u] == [
            'https://math-ege.sdamgia.ru/problem?id=1001',
            'https://math-ege.sdamgia.ru/problem?id=1002',
        ]


class TestSync:
    def test_sync_writes_cache(self, tmp_path, sdamgia_html):
        result = sync(['math'], limit=1, cache_dir=str(tmp_path),
                      problem_ids=['1001'], get=lambda url: sdamgia_html)
        assert result == {'math': 1}
        assert len(read_cache('math', str(tmp_path))['questions']) == 1

    def test_sync_does_not_overwrite_on_failure(self, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=2)
        result = sync(['math'], limit=2, cache_dir=str(tmp_path), get=lambda url: '<html></html>')
        assert result == {}
        assert len(read_cache('math', str(tmp_path))['questions']) == 2

    def test_sync_unknown_category_skipped(self, tmp_path):
        result = sync(['chemistry'], limit=1, cache_dir=str(tmp_path), get=lambda url: '')
        assert result == {}


class TestParseProblemIds:
    def test_extracts_unique(self):
        html = ('<a href="/problem?id=1001">1</a><a href="/problem?id=1001">1</a>'
                '<a href="/problem?id=1002">2</a>')
        assert parse_problem_ids(html) == ['1001', '1002']

    def test_limit(self):
        html = ''.join(f'<a href="/problem?id={i}">x</a>' for i in range(10))
        assert len(parse_problem_ids(html, limit=3)) == 3

    def test_empty(self):
        assert parse_problem_ids('') == []
        assert parse_problem_ids(None) == []

    def test_ignores_test_links(self):
        assert parse_problem_ids('<a href="/test?id=93508173">v</a>') == []


class TestVariantHrefs:
    def test_all_sections(self):
        general = {
            'larinVariants': [{'id': 1, 'href': '/aaa'}],
            'probVariants': [{'id': 2, 'href': '/bbb'}],
            'ourVariants': [{'id': 3}],
        }
        assert variant_hrefs(general) == ['/aaa', '/bbb']

    def test_empty(self):
        assert variant_hrefs({}) == []


class TestDiscover:
    def test_uses_variant_pages(self):
        general = json.dumps({'larinVariants': [{'href': '/X'}]})
        html = {'/newapi/general': general, '/X': '<a href="/problem?id=7">7</a>'}

        ids = discover_problem_ids('math', limit=1, get=lambda url: html[
            url.replace('https://math-ege.sdamgia.ru', '')
        ])
        assert ids == ['7']

    def test_empty_api_and_working_fallback(self, sdamgia_html):
        def get(url):
            if url.endswith('/newapi/general'):
                return '{}'
            assert url.endswith('/problem?id=1001')
            return sdamgia_html

        assert discover_problem_ids('math', 1, get, include_fallback=False) == []
        assert discover_problem_ids('math', 1, get) == ['1001']
        assert fetch_questions('math', limit=1, get=get)[0]['problem_id'] == '1001'

    def test_links_without_seed_padding(self):
        def get(url):
            if url.endswith('/newapi/general'):
                return json.dumps({'larinVariants': [{'href': '/X'}]})
            return '<a href="/problem?id=7">7</a>'

        assert discover_problem_ids('math', 5, get, include_fallback=False) == ['7']

    def test_falls_back_to_seed_window(self):
        def offline(url):
            from urllib.error import URLError
            raise URLError('offline')

        ids = discover_problem_ids('math', limit=5, get=offline)
        assert ids == ['1001', '1002', '1003', '1004', '1005']

    def test_seed_window_limits_probe(self):
        def offline(url):
            from urllib.error import URLError
            raise URLError('offline')

        ids = discover_problem_ids('math', limit=10_000, get=offline)
        assert len(ids) == PROBE_WINDOW


class TestGetQuestionsSource:
    def test_own(self):
        qs = get_questions(['math'], count=3, source='own')
        assert len(qs) == 3
        assert all('source' not in q for q in qs)

    def test_auto_without_cache_is_builtin(self):
        qs = get_questions(['math'], count=3, source='auto')
        assert len(qs) == 3

    def test_auto_with_cache_uses_remote(self, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=4)
        qs = get_questions(['math'], source='auto', cache_dir=str(tmp_path))
        assert len(qs) == 4
        assert qs[0]['source']['name'] == 'РешуЕГЭ'
        assert all('problem_id' in q for q in qs)

    def test_sdamgia_without_cache_is_empty(self):
        assert get_questions(['math'], source='sdamgia') == []

    def test_invalid_source(self):
        with pytest.raises(ValueError, match='source должен быть'):
            get_questions(['math'], source='internet')

    def test_attribution_in_challenge(self, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=5)
        engine = CaptchaEngine(
            categories=['math'], question_count=3, max_errors=1, secret='s',
            questions_source='auto',
        )
        # engine читает кеш из KREMLE_CACHE_DIR (см. conftest)
        import shutil
        from kremle_detect.questions.sdamgia import default_cache_dir
        target = default_cache_dir()
        import os
        os.makedirs(target, exist_ok=True)
        shutil.copy(cache_path('math', str(tmp_path)), os.path.join(target, 'sdamgia-math.json'))

        ch = engine.create_challenge()
        data = ch.to_dict()
        assert data['attribution'] == 'Задания: РешуЕГЭ'
        assert data['sources'][0]['url']
        assert all(q['source']['name'] == 'РешуЕГЭ' for q in data['questions'])
        assert 'ans' not in data['questions'][0]


class TestImagesInRuntime:
    """Картинки в кеше и поведение при выключенном показе рисунков."""

    def _write(self, tmp_path, with_images):
        questions = [{
            'q': 'Найдите f(2) по графику',
            'opts': ['3', '4', '5', '6'],
            'ans': 0,
            'category': 'math',
            'problem_id': '7',
            'source': {'name': 'РешуЕГЭ', 'url': 'https://x.test/problem?id=7',
                       'author': 'Д. Д. Гущин и авторы портала'},
        }]
        if with_images:
            questions[0]['images'] = [{'url': 'https://x.test/img/1.png', 'alt': ''}]
        write_cache('math', questions, cache_dir=str(tmp_path))

    def test_images_filtered_from_runtime(self, tmp_path):
        self._write(tmp_path, with_images=True)
        usable = get_questions(['math'], source='sdamgia', cache_dir=str(tmp_path))
        assert usable == []

        kept = get_questions(['math'], source='sdamgia', cache_dir=str(tmp_path),
                             allow_images=True)
        assert len(kept) == 1

    def test_challenge_passes_images_to_client(self, tmp_path, monkeypatch):
        # движок читает KREMLE_CACHE_DIR (см. conftest), а не tmp_path напрямую
        self._write(sdamgia.default_cache_dir(), with_images=True)
        engine = CaptchaEngine(
            categories=['math'], question_count=1, max_errors=0, secret='s',
            questions_source='sdamgia', questions_images=True,
        )
        challenge = engine.create_challenge()
        data = challenge.to_dict()
        assert data['questions'][0]['images'][0]['url'].endswith('/img/1.png')

    def test_challenge_hides_images_when_disabled(self):
        engine = CaptchaEngine(
            categories=['math'], question_count=1, max_errors=0, secret='s',
            questions_source='own',
        )
        assert engine.questions_images is False
        assert 'images' not in engine.create_challenge().to_dict()['questions'][0]

    def test_template_renders_images(self):
        import os
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'kremle_detect', 'templates', 'kremle_captcha.html',
        )
        html = open(path, encoding='utf-8').read()
        assert 'id="qimages"' in html
        assert 'renderImages' in html
        assert 'q.images' in html


class TestCacheMemo:
    """
    Разобранный кеш запоминается, пока файл не изменился.

    Иначе каждый челлендж заново разбирает JSON на сотни вопросов — это была
    половина стоимости выдачи капчи.
    """

    @pytest.fixture(autouse=True)
    def _clean(self):
        sdamgia.clear_cache_memo()
        yield
        sdamgia.clear_cache_memo()

    def _count_loads(self, monkeypatch):
        calls = []
        original = sdamgia.json.load

        def counting(*args, **kwargs):
            calls.append(1)
            return original(*args, **kwargs)

        monkeypatch.setattr(sdamgia.json, 'load', counting)
        return calls

    def test_second_read_does_not_parse(self, tmp_path, monkeypatch):
        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        calls = self._count_loads(monkeypatch)
        read_cache('math', str(tmp_path))
        read_cache('math', str(tmp_path))
        assert len(calls) == 1

    def test_cache_age_reuses_parsed_cache(self, tmp_path, monkeypatch):
        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        calls = self._count_loads(monkeypatch)
        read_cache('math', str(tmp_path))
        age = cache_age('math', str(tmp_path))
        assert age is not None and age >= 0
        assert len(calls) == 1

    def test_external_change_invalidates(self, tmp_path):
        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        assert read_cache('math', str(tmp_path))['questions'][0]['q'] == 'a'

        path = cache_path('math', str(tmp_path))
        payload = json.loads(open(path, encoding='utf-8').read())
        payload['questions'] = [{'q': 'b', 'opts': ['1'], 'ans': 0}]
        payload['fetched_at'] -= 60
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(payload, f)

        assert read_cache('math', str(tmp_path))['questions'][0]['q'] == 'b'

    def test_write_cache_invalidates(self, tmp_path):
        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        read_cache('math', str(tmp_path))
        write_cache('math', [{'q': 'b', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        assert read_cache('math', str(tmp_path))['questions'][0]['q'] == 'b'

    def test_returned_list_is_a_copy(self, tmp_path):
        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        first = read_cache('math', str(tmp_path))
        first['questions'].clear()

        second = read_cache('math', str(tmp_path))
        assert len(second['questions']) == 1

    def test_broken_file_is_not_memoized(self, tmp_path):
        path = cache_path('math', str(tmp_path))
        tmp_path.mkdir(exist_ok=True, parents=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{ битый json')

        assert read_cache('math', str(tmp_path)) is None

        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        assert read_cache('math', str(tmp_path))['questions'][0]['q'] == 'a'

    def test_clear_cache_memo_forces_reparse(self, tmp_path, monkeypatch):
        write_cache('math', [{'q': 'a', 'opts': ['1'], 'ans': 0}], str(tmp_path))
        calls = self._count_loads(monkeypatch)
        read_cache('math', str(tmp_path))
        sdamgia.clear_cache_memo()
        read_cache('math', str(tmp_path))
        assert len(calls) == 2

    def test_missing_file_is_fine(self, tmp_path):
        assert read_cache('math', str(tmp_path)) is None
        assert cache_age('math', str(tmp_path)) is None


class TestFetchFallback:
    """
    Если задания из варианта не разобрались, перебор идёт дальше.

    Без этого `sync -n 2` зависел от удачи: в вариант могли попасть два
    «непригодных» задания, и команда падала с «ничего не скачалось».
    """

    @pytest.fixture
    def portal(self, sdamgia_html):
        """Портал: вариант ссылается на несуществующие задания, seed-ids живые."""
        def make(junk_ids=('999001', '999002')):
            general = json.dumps({'larinVariants': [{'href': '/variant/1'}]})
            variant = ''.join(f'<a href="/problem?id={pid}">{i}</a>'
                              for i, pid in enumerate(junk_ids))

            def get(url):
                if url.endswith('/newapi/general'):
                    return general
                if url.endswith('/variant/1'):
                    return variant
                if any(pid in url for pid in junk_ids):
                    return '<html><body>Задание не найдено</body></html>'
                return sdamgia_html
            return get
        return make

    def test_falls_back_to_seed_ids(self, portal):
        questions = fetch_questions('math', limit=2, get=portal())
        assert len(questions) == 2
        assert all(q['problem_id'] != '999001' for q in questions)

    def test_sync_does_not_fail_on_unlucky_variant(self, portal, tmp_path):
        result = sync(['math'], limit=2, cache_dir=str(tmp_path), get=portal())
        assert result == {'math': 2}
        assert len(read_cache('math', str(tmp_path))['questions']) == 2

    def test_no_extra_requests_when_limit_reached(self, sdamgia_html):
        general = json.dumps({'larinVariants': [{'href': '/variant/1'}]})
        variant = ('<a href="/problem?id=1001">1</a><a href="/problem?id=1002">2</a>')
        requested = []

        def get(url):
            requested.append(url)
            if url.endswith('/newapi/general'):
                return general
            if url.endswith('/variant/1'):
                return variant
            return sdamgia_html

        fetch_questions('math', limit=2, get=get)
        problems = [u for u in requested if 'problem?id=' in u]
        assert len(problems) == 2   # ровно столько, сколько нужно

    def test_explicit_ids_are_not_extended(self, portal):
        requested = []
        get = portal(junk_ids=('999001',))

        def counting(url):
            requested.append(url)
            return get(url)

        assert fetch_questions('math', limit=3, problem_ids=['999001'],
                               get=counting) == []
        assert [u for u in requested if 'problem?id=' in u] == [
            'https://math-ege.sdamgia.ru/problem?id=999001'
        ]

    def test_fallback_is_bounded(self, portal):
        """Перебор ограничен окном PROBE_WINDOW — бесконечных запросов нет."""
        requested = []

        def get(url):
            requested.append(url)
            return '<html><body>Задание не найдено</body></html>'

        assert fetch_questions('math', limit=2, get=get) == []
        problems = [u for u in requested if 'problem?id=' in u]
        assert len(problems) <= PROBE_WINDOW + 5


class TestDistractorPlausibility:
    """Варианты ответа не должны быть заведомо невозможными."""

    def _numbers(self, options, like):
        return [float(o.replace('−', '-').replace(',', '.')) for o in options]

    def test_probability_stays_within_unit_interval(self):
        options = build_distractors('0,95')
        assert options is not None and len(options) == 3
        assert all(0 <= v <= 1 for v in self._numbers(options, '0,95'))

    def test_small_probability(self):
        options = build_distractors('0,05')
        assert all(0 <= v <= 1 for v in self._numbers(options, '0,05'))

    def test_integer_answers_are_not_negative(self):
        options = build_distractors('100')
        assert all(v >= 0 for v in self._numbers(options, '100'))

    def test_negative_answer_keeps_negative_options(self):
        options = build_distractors('-3')
        assert options is not None and len(options) == 3
        assert any(v < 0 for v in self._numbers(options, '-3'))

    def test_still_returns_three_distinct_options(self):
        for answer in ('0,95', '2', '100', '0,05', '0,5', '1', '0,999', '-3'):
            options = build_distractors(answer)
            assert options is not None, answer
            assert len(options) == 3, answer
            assert len(set(options)) == 3, answer
            assert answer not in options, answer

    def test_falls_back_when_domain_is_narrow(self):
        """Если правдоподобных вариантов не хватает, лучше отдать остальные."""
        options = build_distractors('1')
        assert options is not None and len(options) == 3
