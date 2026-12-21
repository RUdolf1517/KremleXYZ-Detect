"""Общие проверки для пользовательского банка и кеша портала."""


def validate_questions(questions: list) -> None:
    """
    Проверяет формат кастомных вопросов. Бросает ValueError при ошибке.

    Каждый вопрос должен быть dict с полями:
        q   (str)  — текст вопроса
        opts (list) — минимум 2 варианта ответа
        ans (int)  — индекс правильного варианта в opts (0-based)
    """
    for i, q in enumerate(questions):
        validate_question(q, i)


def validate_question(q: dict, i: int) -> None:
    """Проверить запись с её исходным номером в банке."""
    if not isinstance(q, dict):
        raise ValueError(f'Вопрос #{i}: ожидается dict, получено {type(q).__name__}')
    if 'q' not in q or not isinstance(q['q'], str) or not q['q'].strip():
        raise ValueError(f'Вопрос #{i}: поле "q" должно быть непустой строкой')
    if 'opts' not in q or not isinstance(q['opts'], list) or len(q['opts']) < 2:
        raise ValueError(f'Вопрос #{i}: поле "opts" должно быть списком минимум из 2 вариантов')
    seen = set()
    for j, option in enumerate(q['opts']):
        if not isinstance(option, str) or not option.strip():
            raise ValueError(f'Вопрос #{i}: поле "opts[{j}]" должно быть непустой строкой')
        # В заданиях на ударение регистр несёт смысл.
        text = ' '.join(option.split())
        if text in seen:
            raise ValueError(f'Вопрос #{i}: поле "opts[{j}]" повторяет другой вариант')
        seen.add(text)
    if type(q.get('ans')) is not int or not (0 <= q['ans'] < len(q['opts'])):
        raise ValueError(
            f'Вопрос #{i}: поле "ans" должно быть индексом правильного варианта (0–{len(q["opts"])-1})'
        )
