# -*- coding: utf-8 -*-
"""Тесты CLI-подкоманд работы с вопросами (show / sync / cache)."""

import sys

import pytest

from kremle_detect import cli
from kremle_detect.questions import sdamgia


def run_cli(argv, monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['kremle-detect'] + argv)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    return exc.value.code


def run_cli_ok(argv, monkeypatch):
    """Команда без sys.exit()."""
    monkeypatch.setattr(sys, 'argv', ['kremle-detect'] + argv)
    cli.main()


class TestShow:
    def test_own_questions(self, monkeypatch, capsys):
        run_cli_ok(['questions', 'show', '-c', 'math', '-n', '2', '--source', 'own'],
                   monkeypatch)
        out = capsys.readouterr().out
        assert '[1] [math]' in out
        assert '[2] [math]' in out

    def test_builtin_still_works_with_warning(self, monkeypatch, capsys):
        """Устаревший алиас не сломан, но предупреждает — его уберут в 3.0."""
        import warnings

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            run_cli_ok(['questions', 'show', '-c', 'math', '-n', '2',
                        '--source', 'builtin'], monkeypatch)
        assert any(issubclass(item.category, DeprecationWarning) for item in caught)
        assert '[1] [math]' in capsys.readouterr().out

    def test_show_cache_dir_overrides_environment(self, monkeypatch, capsys, tmp_path):
        default, explicit = tmp_path / 'default', tmp_path / 'explicit'
        monkeypatch.setenv('KREMLE_CACHE_DIR', str(default))
        for path, text in [(default, 'Из окружения'), (explicit, 'Из аргумента')]:
            sdamgia.write_cache('math', [{'q': text, 'opts': ['A', 'B'], 'ans': 0}],
                                cache_dir=str(path))

        args = ['questions', 'show', '-c', 'math', '--source', 'sdamgia']
        run_cli_ok([*args, '--cache-dir', str(explicit)], monkeypatch)
        out = capsys.readouterr().out
        assert 'Из аргумента' in out and 'Из окружения' not in out
        run_cli_ok(args, monkeypatch)
        assert 'Из окружения' in capsys.readouterr().out

    def test_legacy_flags(self, monkeypatch, capsys):
        run_cli_ok(['questions', '-c', 'math', '--count', '1'], monkeypatch)
        assert '[1] [math]' in capsys.readouterr().out

    def test_sdamgia_without_cache_exits_1(self, monkeypatch, capsys):
        assert run_cli(['questions', 'show', '-c', 'math', '--source', 'sdamgia'],
                       monkeypatch) == 1
        assert 'questions sync' in capsys.readouterr().err

    def test_shows_attribution(self, monkeypatch, capsys, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=3)
        monkeypatch.setenv('KREMLE_CACHE_DIR', str(tmp_path))
        run_cli_ok(['questions', 'show', '-c', 'math', '-n', '1'], monkeypatch)
        assert 'РешуЕГЭ' in capsys.readouterr().out


class TestSync:
    def test_dry_run_does_not_write(self, monkeypatch, capsys, tmp_path):
        html = ('<div class="prob_maindiv"><div class="pbody">Сколько будет 2+2?</div>'
                '<div class="answer">Ответ: 4</div></div>')
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: html)

        run_cli_ok(['questions', 'sync', '-c', 'math', '-n', '1',
                    '--ids', '1001', '--cache-dir', str(tmp_path), '--dry-run'], monkeypatch)
        out = capsys.readouterr().out
        assert 'задания: 1001' in out
        assert '1 вопрос(ов) — кеш не записан' in out
        assert sdamgia.read_cache('math', str(tmp_path)) is None

    @pytest.mark.parametrize('flags, force', [
        (['--download'], False),
        (['--force-images'], True),
        (['--download', '--force-images'], True),
    ])
    def test_download_dry_run_matches_sync_selection(
        self, monkeypatch, capsys, tmp_path, sdamgia_html_with_image, flags, force,
    ):
        """--download без явного --images: dry-run и реальная синхронизация
        выбирают одинаковый состав заданий; dry-run ничего не пишет и не качает."""
        from kremle_detect import images

        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)
        downloads = []

        def fake_download(url, **kwargs):
            downloads.append(kwargs['force'])
            return {'cached': False}

        monkeypatch.setattr(images, 'download_image', fake_download)

        base = ['questions', 'sync', '-c', 'math', '-n', '1', '--ids', '5',
                '--cache-dir', str(tmp_path), *flags]

        run_cli_ok(base + ['--dry-run'], monkeypatch)
        dry_out = capsys.readouterr().out
        assert '1 вопрос(ов) — кеш не записан' in dry_out
        assert sdamgia.read_cache('math', str(tmp_path)) is None
        assert downloads == []

        run_cli_ok(base, monkeypatch)
        assert downloads and all(value is force for value in downloads)
        real_out = capsys.readouterr().out
        assert '1 вопрос(ов) записано в кеш' in real_out
        assert sdamgia.read_cache('math', str(tmp_path))['questions'][0]['images']

    def test_sync_writes_cache(self, monkeypatch, capsys, tmp_path):
        html = ('<div class="prob_maindiv"><div class="pbody">Сколько будет 2+2?</div>'
                '<div class="answer">Ответ: 4</div></div>')
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: html)

        run_cli_ok(['questions', 'sync', '-c', 'math', '-n', '2',
                    '--ids', '1001,1002', '--cache-dir', str(tmp_path)], monkeypatch)
        out = capsys.readouterr().out
        assert '2 вопрос(ов) записано в кеш' in out
        data = sdamgia.read_cache('math', str(tmp_path))
        assert len(data['questions']) == 2
        assert data['questions'][0]['source']['name'] == 'РешуЕГЭ'

    def test_sync_failure_exits_1(self, monkeypatch, capsys, tmp_path):
        def broken(url):
            from urllib.error import URLError
            raise URLError('offline')

        monkeypatch.setattr(sdamgia, 'http_get', broken)
        code = run_cli(['questions', 'sync', '-c', 'math', '-n', '1',
                        '--cache-dir', str(tmp_path)], monkeypatch)
        assert code == 1
        assert 'Ничего не скачано' in capsys.readouterr().err


class TestCacheCommand:
    def test_empty_cache(self, monkeypatch, capsys, tmp_path):
        run_cli_ok(['questions', 'cache', '--cache-dir', str(tmp_path)], monkeypatch)
        out = capsys.readouterr().out
        assert 'Кеш вопросов' in out
        assert 'пусто' in out

    def test_filled_cache(self, monkeypatch, capsys, tmp_path, write_sdamgia_cache):
        write_sdamgia_cache('math', count=3)
        run_cli_ok(['questions', 'cache', '--cache-dir', str(tmp_path)], monkeypatch)
        out = capsys.readouterr().out
        assert 'math' in out
        assert '3 вопрос' in out
        assert 'только что' in out


class TestCheck:
    """`questions check` — самая простая проверка задания и его картинок."""

    def _patch(self, monkeypatch, html):
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: html)

    def test_plain_task_is_usable(self, monkeypatch, capsys, sdamgia_html):
        self._patch(monkeypatch, sdamgia_html)
        run_cli_ok(['questions', 'check', '1001'], monkeypatch)
        out = capsys.readouterr().out
        assert 'Картинок в условии: 0' in out
        assert 'В капчу пойдёт' in out
        assert 'Ответ:   0,95' in out

    def test_task_with_image_skipped_without_flag(self, monkeypatch, capsys,
                                                 sdamgia_html_with_image):
        self._patch(monkeypatch, sdamgia_html_with_image)
        code = run_cli(['questions', 'check', '1001'], monkeypatch)
        out = capsys.readouterr().out
        assert code == 3
        assert 'Картинок в условии: 2' in out
        assert 'есть картинка' in out

    def test_task_with_image_usable_with_flag(self, monkeypatch, capsys,
                                             sdamgia_html_with_image):
        self._patch(monkeypatch, sdamgia_html_with_image)
        run_cli_ok(['questions', 'check', '1001', '--images'], monkeypatch)
        out = capsys.readouterr().out
        assert 'В капчу пойдёт' in out
        assert 'img/graph.png' in out

    def test_json_output(self, monkeypatch, capsys, sdamgia_html_with_image):
        self._patch(monkeypatch, sdamgia_html_with_image)
        run_cli_ok(['questions', 'check', '1001', '--images', '--json'], monkeypatch)
        import json as _json
        data = _json.loads(capsys.readouterr().out)
        assert data['problem_id'] == '1001'
        assert len(data['images']) == 2
        # без --images задание с рисунком не годится для капчи
        assert data['usable'] is True
        assert data['question']['opts'][data['question']['ans']] == '3'

    def test_network_error(self, monkeypatch, capsys):
        def boom(url):
            raise OSError('network down')

        monkeypatch.setattr(sdamgia, 'http_get', boom)
        assert run_cli(['questions', 'check', '1'], monkeypatch) == 1
        assert 'Не удалось скачать' in capsys.readouterr().err

    def test_unparsable_page(self, monkeypatch, capsys):
        self._patch(monkeypatch, '<html><body>ничего</body></html>')
        assert run_cli(['questions', 'check', '1'], monkeypatch) == 2
        assert 'не разобрались' in capsys.readouterr().err

    def test_text_answer_not_usable(self, monkeypatch, capsys):
        html = ('<div class="prob_maindiv"><div class="pbody">Назовите город</div>'
                '<div class="answer">Ответ: Москва</div></div>')
        self._patch(monkeypatch, html)
        assert run_cli(['questions', 'check', '1'], monkeypatch) == 3
        assert 'В капчу НЕ пойдёт' in capsys.readouterr().out


class TestSyncImages:
    def test_sync_with_images_flag(self, monkeypatch, capsys, tmp_path,
                                   sdamgia_html_with_image):
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)
        run_cli_ok(['questions', 'sync', '-c', 'math', '-n', '1', '--ids', '5',
                    '--images', '--cache-dir', str(tmp_path)], monkeypatch)
        data = sdamgia.read_cache('math', str(tmp_path))
        assert data['questions'][0]['images']

    def test_sync_without_flag_skips_images(self, monkeypatch, capsys, tmp_path,
                                            sdamgia_html_with_image):
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)
        code = run_cli(['questions', 'sync', '-c', 'math', '-n', '1', '--ids', '5',
                        '--cache-dir', str(tmp_path)], monkeypatch)
        assert code == 1
        assert sdamgia.read_cache('math', str(tmp_path)) is None


class TestSyncDownloadImages:
    """`questions sync --download` — картинки в локальный кеш."""

    def _fake_download(self, monkeypatch, cache_dir):
        from kremle_detect import images

        calls = []

        def fake(url, **kwargs):
            calls.append(url)
            stored = images.store_image(url, b'\x89PNG\r\n\x1a\n' + b'\x00' * 8,
                                        'image/png', cache_dir=cache_dir)
            stored['cached'] = False
            return stored

        monkeypatch.setattr(images, 'download_image', fake)
        return calls

    def test_download_stores_images(self, monkeypatch, capsys, tmp_path,
                                    sdamgia_html_with_image):
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)
        calls = self._fake_download(monkeypatch, str(tmp_path))

        run_cli_ok(['questions', 'sync', '-c', 'math', '-n', '1', '--ids', '5',
                    '--download', '--cache-dir', str(tmp_path)], monkeypatch)
        out = capsys.readouterr().out
        assert 'скачано: 2' in out
        assert len(calls) == 2
        # --download включает --images: задание с рисунком попало в кеш
        assert sdamgia.read_cache('math', str(tmp_path))['questions'][0]['images']

    def test_download_reports_failures_without_failing(self, monkeypatch, capsys,
                                                       tmp_path, sdamgia_html_with_image):
        from kremle_detect import images

        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)

        def boom(url, **kwargs):
            raise images.ImageError('404')

        monkeypatch.setattr(images, 'download_image', boom)
        run_cli_ok(['questions', 'sync', '-c', 'math', '-n', '1', '--ids', '5',
                    '--download', '--cache-dir', str(tmp_path)], monkeypatch)
        captured = capsys.readouterr()
        assert 'ошибок: 2' in captured.out
        assert '404' in captured.err

    def test_without_download_mentions_hotlinks(self, monkeypatch, capsys, tmp_path):
        html = ('<div class="prob_maindiv"><div class="pbody">Сколько будет 2+2?</div>'
                '<div class="answer">Ответ: 4</div></div>')
        monkeypatch.setattr(sdamgia, 'http_get', lambda url: html)
        run_cli_ok(['questions', 'sync', '-c', 'math', '-n', '1', '--ids', '1',
                    '--cache-dir', str(tmp_path)], monkeypatch)
        assert '--download' in capsys.readouterr().out


class TestCheckDownload:
    def test_download_prints_local_url(self, monkeypatch, capsys, tmp_path,
                                       sdamgia_html_with_image):
        from kremle_detect import images

        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)
        monkeypatch.setenv('KREMLE_CACHE_DIR', str(tmp_path))

        def fake(url, **kwargs):
            stored = images.store_image(url, b'\x89PNG\r\n\x1a\n' + b'\x00' * 8,
                                        'image/png', cache_dir=str(tmp_path))
            stored['cached'] = False
            return stored

        monkeypatch.setattr(images, 'download_image', fake)
        run_cli_ok(['questions', 'check', '5', '--download'], monkeypatch)
        out = capsys.readouterr().out
        assert '/kremle/img/' in out
        assert images.stats(str(tmp_path))['count'] == 2

    def test_json_reports_cached_images(self, monkeypatch, capsys, tmp_path,
                                        sdamgia_html_with_image):
        import json as jsonlib

        from kremle_detect import images

        monkeypatch.setattr(sdamgia, 'http_get', lambda url: sdamgia_html_with_image)
        monkeypatch.setenv('KREMLE_CACHE_DIR', str(tmp_path))

        def fake(url, **kwargs):
            stored = images.store_image(url, b'\x89PNG\r\n\x1a\n' + b'\x00' * 8,
                                        'image/png', cache_dir=str(tmp_path))
            stored['cached'] = False
            return stored

        monkeypatch.setattr(images, 'download_image', fake)
        run_cli_ok(['questions', 'check', '5', '--download', '--json'], monkeypatch)
        payload = jsonlib.loads(capsys.readouterr().out)
        assert payload['usable'] is True
        assert all(item['ok'] for item in payload['images_cached'])


class TestImagesCommand:
    """`questions images` — размер и чистка кеша рисунков."""

    def _store(self, tmp_path, name):
        from kremle_detect import images

        return images.store_image(f'https://cdn.example.test/{name}.png',
                                  b'\x89PNG\r\n\x1a\n' + b'\x00' * 64,
                                  'image/png', cache_dir=str(tmp_path))

    def test_empty(self, monkeypatch, capsys, tmp_path):
        run_cli_ok(['questions', 'images', '--cache-dir', str(tmp_path)], monkeypatch)
        out = capsys.readouterr().out
        assert 'пусто' in out
        assert '--download' in out

    def test_stats(self, monkeypatch, capsys, tmp_path):
        self._store(tmp_path, 'a')
        run_cli_ok(['questions', 'images', '--cache-dir', str(tmp_path)], monkeypatch)
        out = capsys.readouterr().out
        assert '1 файл(ов)' in out

    def test_clear(self, monkeypatch, capsys, tmp_path):
        from kremle_detect import images

        self._store(tmp_path, 'a')
        run_cli_ok(['questions', 'images', '--cache-dir', str(tmp_path), '--clear'],
                   monkeypatch)
        assert 'очищен' in capsys.readouterr().out
        assert images.stats(str(tmp_path))['count'] == 0

    def test_prune_zero(self, monkeypatch, capsys, tmp_path):
        from kremle_detect import images

        self._store(tmp_path, 'a')
        self._store(tmp_path, 'b')
        run_cli_ok(['questions', 'images', '--cache-dir', str(tmp_path), '--prune', '0'],
                   monkeypatch)
        out = capsys.readouterr().out
        assert 'Удалено 2 старых рисунков' in out
        assert images.stats(str(tmp_path))['count'] == 0

    def test_prune_nothing_to_do(self, monkeypatch, capsys, tmp_path):
        self._store(tmp_path, 'a')
        run_cli_ok(['questions', 'images', '--cache-dir', str(tmp_path), '--prune', '64'],
                   monkeypatch)
        assert 'Чистить нечего' in capsys.readouterr().out

    def test_prune_and_clear_are_exclusive(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, 'argv', ['kremle-detect', 'questions', 'images',
                                          '--prune', '1', '--clear'])
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2


class TestNumericArgs:
    def test_out_of_range_numbers_are_usage_errors(self, monkeypatch, capsys, tmp_path):
        from kremle_detect import images
        from kremle_detect import questions as questions_pkg

        # Граничные допустимые значения: работают и не падают.
        calls = []

        def fake_get_questions(**kwargs):
            calls.append(kwargs)
            return [{'q': 'Вопрос', 'opts': ['а', 'б'], 'ans': 0, 'category': 'math'}]

        def fake_sync(cats, **kwargs):
            calls.append(kwargs)
            return {cat: 0 for cat in cats}

        monkeypatch.setattr(questions_pkg, 'get_questions', fake_get_questions)
        monkeypatch.setattr(sdamgia, 'sync', fake_sync)
        run_cli_ok(['questions', '-n', '1'], monkeypatch)
        run_cli_ok(['questions', 'show', '--source', 'own+sdamgia', '--mixed-ratio', '0'],
                   monkeypatch)
        run_cli_ok(['questions', 'show', '--source', 'own+sdamgia', '--mixed-ratio', '1'],
                   monkeypatch)
        run_cli_ok(['questions', 'sync', '--limit', '1', '--cache-dir', str(tmp_path)],
                   monkeypatch)
        run_cli_ok(['questions', 'images', '--cache-dir', str(tmp_path), '--prune', '0'],
                   monkeypatch)
        assert calls[0]['count'] == 1
        assert calls[1]['mixed_ratio'] == 0.0
        assert calls[2]['mixed_ratio'] == 1.0
        assert calls[3]['limit'] == 1
        assert 'Чистить нечего' in capsys.readouterr().out

        # Неверные значения: код 2, имя параметра и диапазон в сообщении, без traceback,
        # без сети и без работы с файлами.
        def forbidden(*args, **kwargs):
            raise AssertionError('при неверных аргументах сеть и файлы не используются')

        monkeypatch.setattr(questions_pkg, 'get_questions', forbidden)
        monkeypatch.setattr(sdamgia, 'sync', forbidden)
        monkeypatch.setattr(sdamgia, 'fetch_questions', forbidden)
        monkeypatch.setattr(images, 'prune', forbidden)
        monkeypatch.setattr(images, 'clear', forbidden)

        cases = [
            (['questions', 'show', '-c', 'math', '--source', 'own', '-n', '-1'],
             '--count', ['не меньше 1']),
            (['questions', '-n', '0'], '--count', ['не меньше 1']),
            (['questions', 'show', '--source', 'own+sdamgia', '--mixed-ratio', '2'],
             '--mixed-ratio', ['от 0 до 1']),
            (['questions', 'show', '--mixed-ratio', '-0.1'],
             '--mixed-ratio', ['от 0 до 1']),
            (['questions', 'show', '--mixed-ratio', 'nan'],
             '--mixed-ratio', ['конечное', 'от 0 до 1']),
            (['questions', 'images', '--prune', '-1'],
             '--prune', ['не меньше 0']),
            (['questions', 'images', '--prune', 'inf'],
             '--prune', ['конечное', 'не меньше 0']),
            (['questions', 'images', '--prune', '1e308'],
             '--prune', ['слишком велик']),
            (['questions', 'sync', '--limit', '0'],
             '--limit', ['не меньше 1']),
            (['questions', 'sync', '-n', '-5'],
             '--limit', ['не меньше 1']),
        ]
        for argv, flag, expected in cases:
            monkeypatch.setattr(sys, 'argv', ['kremle-detect'] + argv)
            with pytest.raises(SystemExit) as exc:
                cli.main()
            err = capsys.readouterr().err
            assert exc.value.code == 2, argv
            assert flag in err, (argv, err)
            for fragment in expected:
                assert fragment in err, (argv, err)
            assert 'Traceback' not in err, argv
