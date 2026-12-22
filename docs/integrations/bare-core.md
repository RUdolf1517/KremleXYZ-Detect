# Голое ядро

> «Ядро без единой внешней зависимости — это не аскетизм, это суверенитет.»

В собственном приложении вы разбираете запрос и выбираете ответ.
Ядро определяет сигналы, создаёт капчу и проверяет ответы.

## Детекция

```python
from kremle_detect import detect

result = detect({
    'User-Agent': 'Mozilla/5.0 ... YaBrowser/24.1 ...',
    'Referer': 'https://yandex.ru/search/?text=...',
    'Sec-CH-UA': '"Yandex";v="24"',
})

if result:
    print(result.reason)   # yandex_browser | yandex_bot | yandex_referrer | yandex_client_hints
```

`detect()` всегда возвращает `DetectResult`. Проверка `if result` эквивалентна
`if result.detected`. Поля `browser`, `bot`, `referrer` и `client_hints` —
независимые булевы признаки. Сработать могут сразу несколько. Свойство
`reason` возвращает одну причину по приоритету (бот, браузер, Client Hints,
реферер) или `None`, если совпадений нет. Действие выбирает приложение.

## Капча

Пример можно запустить без сети. В небольшом банке фактический порог
ошибок ниже запрошенного. В адаптивном режиме он тоже может меняться.

```python
import secrets
from kremle_detect import CaptchaEngine

engine = CaptchaEngine(
    only_extra=True,
    extra_questions=[{'q': 'Дважды два?', 'opts': ['3', '4'], 'ans': 1}],
    question_count=6,
    max_errors=3,
    secret=secrets.token_urlsafe(32),
)
client_ip = '192.0.2.1'
challenge = engine.create_challenge(ip=client_ip)
data_for_client = challenge.to_dict(max_errors=challenge.max_errors)
assert data_for_client['max_errors'] == 0
assert 'ans' not in data_for_client['questions'][0]
```

Создавайте движок один раз для приложения. Для нескольких воркеров задайте
общий секрет через конфигурацию и общее хранилище. Клиенту отправляйте
`data_for_client`. В нём есть срок действия `expires_in` и варианты ответов.

## Показать HTML

Штатная функция интеграций экранирует JSON при подстановке в шаблон,
включая последовательность `</script>` в тексте вопроса. Функция находится
во внутреннем модуле пакета.

```python
from importlib.resources import files
from kremle_detect.integrations._common import render_captcha_html

template = files('kremle_detect').joinpath('templates').joinpath('kremle_captcha.html')
html = render_captcha_html(template.read_text(encoding='utf-8'), data_for_client)
```

## Проверить ответ

В следующем запросе передайте токен и ответы клиента. Индексы начинаются с
нуля. Движок перемешивает варианты, поэтому в примере ищем позицию ответа
в том порядке, в котором их увидел пользователь.

```python
options = data_for_client['questions'][0]['opts']
answers = {'0': options.index('4')}
verification = engine.verify(data_for_client['token'], answers, ip=client_ip)
assert verification['passed']
assert verification['max_errors'] == data_for_client['max_errors']
```

После оценки токен использован. Сохраняйте отметку в сессии только при
`verification['passed']`. При ошибке учитывайте поле `error` в результате.

## Сессия «капча пройдена»

Формат отметки — обычный словарь, его можно положить в любую сессию: Flask,
Django, Starlette или свою.

```python
from kremle_detect.session import (
    SESSION_KEY, build_verification, is_verified, remaining_seconds,
)

# после успешной проверки
session[SESSION_KEY] = build_verification(ip=client_ip, ua=user_agent, ttl=86400)

# на каждом запросе
if is_verified(session.get(SESSION_KEY), ip=client_ip, ua=user_agent):
    ...   # пропускаем

left = remaining_seconds(session.get(SESSION_KEY))   # сколько ещё действует
```

`is_verified` проверяет срок и, если включены привязки, IP и отпечаток
`User-Agent`. Старый флаг `session['kremle_ok'] = True`, записанный версией
≤ 2.6, считается просроченным: один раз перепройти — зато вечного прохода с
одной куки больше нет.

---

*Дисклеймер: патриотический пафос на этой странице — сатира в жанре
государственнического текста, а не политическая позиция проекта и не
рекомендация блокировать чьи-либо браузеры. Технические утверждения — правда,
их проверяют тесты; идеологические — шутка.*
