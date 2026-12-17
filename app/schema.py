"""Проверка Draft 2020-12 и атомарное применение RFC 6902 к копии схемы."""

import json

import jsonpatch
from jsonpointer import JsonPointerException
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

DRAFT = "https://json-schema.org/draft/2020-12/schema"
MAX_SCHEMA = 100_000


def dump(value) -> str:
    """Сериализовать JSON без нестандартных чисел NaN и Infinity."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def parse(text: str):
    """Разобрать JSON, отклоняя повторяющиеся ключи и нечисловые константы."""

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'Ключ «{key}» встречается несколько раз.')
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError(f'Значение {value} недопустимо в JSON.')

    try:
        return json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject_constant)
    except json.JSONDecodeError as error:
        raise ValueError(
            f'Ошибка JSON, строка {error.lineno}, столбец {error.colno}.'
        ) from error
    except RecursionError as error:
        raise ValueError('JSON содержит слишком много уровней вложенности.') from error


def check_schema(value):
    """Проверить структуру схемы по метасхеме. Вернуть проверенный объект."""
    try:
        serialized = dump(value)
        serialized.encode('utf-8')
        if len(serialized) > MAX_SCHEMA:
            raise ValueError('Схема превышает лимит в 100 000 символов.')
        if isinstance(value, dict) and value.get('$schema', DRAFT) not in (DRAFT, DRAFT + '#'):
            raise ValueError('Выберите диалект JSON Schema Draft 2020-12.')
        Draft202012Validator.check_schema(value)
    except SchemaError as error:
        path = '/'.join(str(part) for part in error.absolute_path) or 'корень'
        raise ValueError(f'Некорректная JSON-схема ({path}). {error.message[:220]}') from error
    except UnicodeEncodeError as error:
        raise ValueError('Схема содержит недопустимый символ Unicode.') from error
    except RecursionError as error:
        raise ValueError('Схема содержит слишком много уровней вложенности.') from error
    return value


def apply_patch(schema, operations):
    """Применить операции к копии. При любой ошибке исходная версия сохраняется."""
    if not isinstance(operations, list) or not 1 <= len(operations) <= 100:
        raise ValueError('JSON Patch должен содержать от 1 до 100 операций.')
    for operation in operations:
        if not isinstance(operation, dict) or not isinstance(operation.get('path'), str):
            raise ValueError('У каждой операции должен быть строковый путь path.')
        if operation.get('op') in ('copy', 'move') and not isinstance(operation.get('from'), str):
            raise ValueError('Операции copy и move требуют строковый путь from.')
    try:
        candidate = jsonpatch.apply_patch(schema, operations, in_place=False)
    except (jsonpatch.JsonPatchException, JsonPointerException, TypeError, KeyError, ValueError, RecursionError) as error:
        raise ValueError(f'Не удалось применить JSON Patch. {str(error)[:200]}') from error
    return check_schema(candidate)
