"""Интерфейс помощника и две реализации: OpenAI и локальный имитатор."""

import os
import re
from urllib.error import URLError
from urllib.request import Request, urlopen

from .schema import DRAFT, dump, parse

SYSTEM_PROMPT = """Ты проектируешь JSON Schema Draft 2020-12.
На запрос generate верни JSON-объект {"schema": ...}.
На запрос edit верни {"patch": [...]} с операциями RFC 6902.
Изменяй только то, что явно запрашивает пользователь. Сохраняй остальные ограничения.
Если не хватает данных, верни {"questions": ["Конкретный вопрос по-русски?"]}.
messages содержит исходный запрос и последующие уточнения пользователя.
Не добавляй Markdown или текст за пределами JSON-объекта. Не придумывай бизнес-требования."""

TYPES = {
    'string': r'string|строк\w*',
    'integer': r'integer|цел(?:ое|ых|ого|ый)(?:\s+числ\w*)?',
    'number': r'number|числ\w*',
    'boolean': r'boolean|логическ\w*|булев\w*',
    'array': r'array|массив\w*',
    'object': r'object|объект\w*',
    'null': r'null',
}
TYPE_PATTERN = '|'.join(f'(?:{pattern})' for pattern in TYPES.values())
FIELD_NAME = r'[^\W\d]\w*'
# Для кириллических имён требуется разделитель или «тип», чтобы обычный русский текст
# вроде «схему объекта» не превращался в объявление свойства.
FIELD = re.compile(
    rf'\b(?P<name>{FIELD_NAME}(?=\s*[(:–—-]|\s+типа?\s)|[A-Za-z_][A-Za-z_0-9]*)\s*'
    rf'(?:\(\s*|[:–—-]\s*|\s+)'
    rf'(?:типа\s+|тип\s+)?(?:(?:не)?обязательн\w*\s+)?(?P<type>{TYPE_PATTERN})\b',
    re.IGNORECASE,
)
NONNEGATIVE = re.compile(r'не\s+(?:меньше|ниже)\s+(?:нул[яь]|0)\b|>=\s*0\b|неотрицательн', re.I)


def json_type(word: str) -> str:
    return next(name for name, pattern in TYPES.items() if re.fullmatch(pattern, word, re.I))


def pointer(name: str) -> str:
    return name.replace('~', '~0').replace('/', '~1')


def questions(*items):
    return {'questions': list(items)}


class ProviderError(Exception):
    """Поставщик ответил ошибкой или нарушил контракт ответа."""


class DemoAssistant:
    """Распознаёт ограниченный набор команд по правилам и работает без сети."""

    mode = 'demo'

    def ask(self, action, messages, schema=None):
        text = '\n'.join(messages)
        if action == 'generate':
            return self.generate(text)
        if not isinstance(schema, dict) or schema.get('type') not in ('object', None):
            return questions('Откройте JSON-редактор или выберите схему с типом object.')
        return self.edit(text, schema)

    def generate(self, text):
        matches = list(FIELD.finditer(text))
        if not matches:
            return questions('Какие поля должны быть в объекте? Укажите имя, тип и обязательность каждого поля, например id: обязательная строка.')
        properties, required = {}, []
        prefix = text[:matches[0].start()]
        all_required = bool(re.search(r'\b(?:все поля|оба поля)\s+обязательн', text, re.I))
        tail = text[matches[-1].end():]
        all_required |= bool(len(matches) > 1 and re.match(r'[^,;\n]*\)\s+обязательны\b', tail, re.I))
        for index, match in enumerate(matches):
            name, kind = match['name'], json_type(match['type'])
            next_start = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            details = text[match.start():next_start]
            property_schema = {'type': kind}
            if kind in ('integer', 'number'):
                if NONNEGATIVE.search(details):
                    property_schema['minimum'] = 0
                else:
                    minimum = re.search(r'(?:минимум|не меньше|>=)\s*(-?\d+(?:[.,]\d+)?)', details, re.I)
                    if minimum:
                        value = minimum[1].replace(',', '.')
                        property_schema['minimum'] = float(value) if '.' in value else int(value)
            properties[name] = property_schema
            optional = re.search(r'\bнеобязательн|\bопциональн|\boptional\b', details, re.I)
            explicit_required = re.search(r'\bобязательн|\brequired\b', details, re.I)
            first_required = index == 0 and bool(re.search(r'\bобязательн\w*\s+пол[ея]\s*$', prefix, re.I))
            if not optional and (all_required or explicit_required or first_required) and name not in required:
                required.append(name)
        return {'schema': {
            '$schema': DRAFT, 'type': 'object', 'properties': properties, 'required': required,
        }}

    def edit(self, text, schema):
        props = schema.get('properties', {})
        required = list(schema.get('required', []))
        delete = re.search(rf'\bудали(?:ть)?\s+(?:поле\s+)?\W*({FIELD_NAME})', text, re.I)
        if delete:
            name = delete[1]
            if name not in props:
                raise ValueError(f'Поля «{name}» нет в текущей схеме.')
            patch = [{'op': 'remove', 'path': '/properties/' + pointer(name)}]
            if name in required:
                patch.append({'op': 'remove', 'path': '/required/' + str(required.index(name))})
            return {'patch': patch}

        addition = re.search(r'\bдобав(?:ь|ить|ьте)\b', text, re.I)
        change = re.search(
            rf'\b(?:измени|поменяй|замени)\s+(?:тип\s+)?(?:пол[ея]\s+)?'
            rf'[\x60"“«]?({FIELD_NAME})[\x60"”»]?\s+(?:на|тип)\s+(?:тип\s+)?({TYPE_PATTERN})\b',
            text, re.I,
        )
        match = FIELD.search(text) if addition else None
        if match:
            name, kind = match['name'], json_type(match['type'])
            if name in props:
                raise ValueError(f'Поле «{name}» уже существует.')
            operation = {'op': 'add', 'path': '/properties/' + pointer(name), 'value': {'type': kind}}
            if 'properties' not in schema:
                operation = {'op': 'add', 'path': '/properties', 'value': {name: {'type': kind}}}
            patch = [operation]
            if re.search(r'\bобязательн\w*', text, re.I) and name not in required:
                path, value = ('/required/-', name) if 'required' in schema else ('/required', [name])
                patch.append({'op': 'add', 'path': path, 'value': value})
            return {'patch': patch}
        if change:
            name, kind = change[1], json_type(change[2])
            if name not in props or not isinstance(props[name], dict):
                raise ValueError(f'Тип поля «{name}» можно изменить в JSON-редакторе.')
            return {'patch': [{'op': 'add', 'path': f'/properties/{pointer(name)}/type', 'value': kind}]}
        return questions('Уточните действие, имя поля и тип. Например: «Добавь необязательное поле currency типа string».')


class OpenAIAssistant:
    """Вызывает Chat Completions с JSON mode. Ключ доступен только на сервере."""

    mode = 'openai'

    def __init__(self, key, model):
        self.key = key
        self.model = model

    def ask(self, action, messages, schema=None):
        task = {'action': action, 'messages': messages}
        if action == 'edit':
            task['schema'] = schema
        body = {
            'model': self.model,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': SYSTEM_PROMPT},
                {'role': 'user', 'content': dump(task)},
            ],
        }
        request = Request(
            'https://api.openai.com/v1/chat/completions',
            data=dump(body).encode('utf-8'),
            headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'},
            method='POST',
        )
        # Тайм-аут сокета настраивается, чтобы можно было учесть задержку модели.
        timeout = float(os.getenv('LLM_EDIT_TIMEOUT', '3') if action == 'edit'
                        else os.getenv('LLM_GENERATE_TIMEOUT', '15'))
        try:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError('Ответ слишком большой.')
            completion = parse(raw.decode('utf-8'))
            return parse(completion['choices'][0]['message']['content'])
        except (URLError, OSError, TypeError, IndexError, KeyError, ValueError) as error:
            raise ProviderError('Не удалось получить ответ от LLM. Повторите запрос или уточните описание.') from error


def configured_assistant():
    """Включить API при наличии серверного ключа, иначе использовать имитатор."""
    key = os.getenv('OPENAI_API_KEY', '').strip()
    if key:
        return OpenAIAssistant(key, os.getenv('OPENAI_MODEL', 'gpt-4o-mini'))
    return DemoAssistant()


def verify_reply(reply, expected):
    """Отделить уточнение от содержательного ответа и проверить форму сообщения."""
    if isinstance(reply, dict):
        if set(reply) == {expected}:
            return reply
        if set(reply) == {'questions'}:
            items = reply['questions']
            if isinstance(items, list) and 1 <= len(items) <= 6 and all(
                isinstance(item, str) and 1 <= len(item.strip()) <= 500 for item in items
            ):
                return reply
    raise ProviderError('Помощник вернул ответ неожиданного формата. Повторите запрос.')
