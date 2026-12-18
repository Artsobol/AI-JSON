"""Интеграционные проверки сценариев Ф-01–Ф-09 и изоляции данных."""

import json
import os
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from app.assistant import DemoAssistant, ProviderError
from app.main import create_app
from app.schema import apply_patch
from app.store import Store

ORDER = 'Создай JSON-схему объекта заказа. Поля orderId (строка) и total (число не меньше нуля) обязательны'
CURRENCY = 'Добавь необязательное поле currency типа string'
ACCOUNT = {'login': 'analyst', 'password': 'test-password-123'}


class ControlledAssistant(DemoAssistant):
    """Имитировать поставщика, который может вернуть заранее заданный ответ или ошибку."""

    response = None

    def ask(self, action, messages, schema=None):
        if isinstance(self.response, Exception):
            raise self.response
        if self.response is not None:
            return self.response
        return super().ask(action, messages, schema)


class AppTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(os.getenv('TEST_DATABASE_URL') or directory.name + '/test.sqlite3')
        self.assistant = ControlledAssistant()
        self.app = create_app(self.store, self.assistant)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        if self.store.postgres:
            # Каждый прогон с PostgreSQL использует новый логин и свои записи.
            from uuid import uuid4

            self.account = ACCOUNT | {'login': 'test-' + uuid4().hex[:16]}
        else:
            self.account = ACCOUNT

    def register(self):
        result = self.client.post('/api/register', json=self.account)
        self.assertEqual(result.status_code, 201, result.text)

    def generated(self):
        response = self.client.post('/api/schemas/generate', json={'title': 'Заказ', 'messages': [ORDER]})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertIn('id', result, result)
        return result

    def test_registration_login_logout_and_password_hash(self):
        self.assertEqual(self.client.get('/api/schemas').status_code, 401)
        self.register()
        self.assertEqual(self.client.post('/api/register', json=self.account).status_code, 409)
        stored = self.store.account(self.account['login'])
        self.assertNotEqual(stored['password_hash'], self.account['password'])
        self.assertEqual(self.client.get('/api/me').json()['login'], self.account['login'])
        token = self.client.cookies.get('schema_session')
        self.assertEqual(self.client.post('/api/logout').status_code, 204)
        self.client.cookies.set('schema_session', token)
        self.assertEqual(self.client.get('/api/me').status_code, 401)
        self.client.cookies.clear()
        self.assertEqual(self.client.post('/api/login', json=self.account | {'password': 'wrong-password'}).status_code, 401)
        self.assertEqual(self.client.post('/api/login', json=self.account).status_code, 200)

    def test_generation_chat_and_patch_failure_are_atomic(self):
        self.register()
        generated = self.generated()
        schema = generated['content']
        validator = Draft202012Validator(schema)
        self.assertTrue(validator.is_valid({'orderId': 'A-001', 'total': 0}))
        self.assertFalse(validator.is_valid({'orderId': 'A-001', 'total': -1}))
        self.assertFalse(validator.is_valid({'total': 5}))
        base = '/api/schemas/' + generated['id']
        edited = self.client.post(base + '/edit', json={'base': 1, 'messages': [CURRENCY]})
        self.assertEqual(edited.status_code, 200, edited.text)
        expected = schema | {'properties': schema['properties'] | {'currency': {'type': 'string'}}}
        self.assertEqual(edited.json()['content'], expected)
        history = self.client.get(base + '/history').json()
        self.assertEqual(history[0]['patch'][0]['path'], '/properties/currency')
        self.assertEqual(history[0]['author'], self.account['login'])
        self.assertEqual(history[0]['note'], CURRENCY)
        self.assertTrue(history[0]['created'])

        self.assistant.response = {'patch': [
            {'op': 'add', 'path': '/properties/note', 'value': {'type': 'string'}},
            {'op': 'remove', 'path': '/properties/missing'},
        ]}
        rejected = self.client.post(base + '/edit', json={'base': 2, 'messages': ['Ошибочная правка']})
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertEqual(self.client.get(base).json()['content'], expected)
        self.assertEqual(len(self.client.get(base + '/history').json()), 2)

    def test_clarification_over_multiple_turns(self):
        self.register()
        messages = ['Создай схему заявки, состав полей пока неизвестен']
        endpoint = '/api/schemas/generate'
        answer = self.client.post(endpoint, json={'title': 'Заявка', 'messages': messages})
        self.assertIn('questions', answer.json())
        self.assertEqual(self.client.get('/api/schemas').json(), [])
        answer = self.client.post(endpoint, json={
            'title': 'Заявка', 'messages': messages + ['id — обязательная строка'],
        })
        result = answer.json()['content']
        self.assertEqual(result['properties']['id'], {'type': 'string'})
        self.assertEqual(result['required'], ['id'])

    def test_generation_and_chat_preserve_cyrillic_property_names(self):
        self.register()
        generated = self.client.post('/api/schemas/generate', json={
            'title': 'Заказ',
            'messages': [
                'Создай схему объекта заказа',
                'id: обязательное число\nимя: обязательная строка\nописание: строка\nцена: число',
            ],
        })
        self.assertEqual(generated.status_code, 200, generated.text)
        snapshot = generated.json()
        self.assertEqual(snapshot['content']['properties'], {
            'id': {'type': 'number'},
            'имя': {'type': 'string'},
            'описание': {'type': 'string'},
            'цена': {'type': 'number'},
        })
        self.assertEqual(snapshot['content']['required'], ['id', 'имя'])

        edit = '/api/schemas/' + snapshot['id'] + '/edit'
        for revision, command in enumerate([
            'Добавь необязательное поле валюта типа string',
            'Измени тип поля цена на integer',
            'Удали поле имя',
        ], start=1):
            result = self.client.post(edit, json={'base': revision, 'messages': [command]})
            self.assertEqual(result.status_code, 200, result.text)
        final = result.json()['content']
        self.assertEqual(final['properties'], {
            'id': {'type': 'number'},
            'описание': {'type': 'string'},
            'цена': {'type': 'integer'},
            'валюта': {'type': 'string'},
        })
        self.assertEqual(final['required'], ['id'])

    def test_manual_validation_restore_history_and_stale_save(self):
        self.register()
        generated = self.generated()
        base = '/api/schemas/' + generated['id']
        for invalid in ('{"type": "string"', '{"type": "unknown"}', '{"x": 1, "x": 2}', '{"x": 1e500}'):
            self.assertEqual(self.client.post('/api/validate', json={'text': invalid}).status_code, 422)
            self.assertEqual(self.client.put(base, json={'base': 1, 'text': invalid}).status_code, 422)
        self.assertEqual(len(self.client.get(base + '/history').json()), 1)
        schema = generated['content']
        self.assertEqual(self.client.post('/api/validate', json={'text': json.dumps(schema)}).status_code, 200)

        revised = schema | {'properties': schema['properties'] | {'comment': {'type': 'string'}}}
        save = self.client.put(base, json={'base': 1, 'text': json.dumps(revised)})
        self.assertEqual(save.status_code, 200, save.text)
        self.assertEqual(save.json()['content'], revised)
        self.assertEqual(self.client.put(base, json={'base': 1, 'text': 'true'}).status_code, 409)
        self.assertEqual(self.client.get(base + '/versions/1').json()['content'], schema)
        restored = self.client.post(base + '/versions/1/restore', json={'base': 2})
        self.assertEqual(restored.json()['content'], schema)
        self.assertEqual(restored.json()['revision'], 3)
        for revision in range(3, 12):
            new_schema = schema | {'description': str(revision)}
            answer = self.client.put(base, json={'base': revision, 'text': json.dumps(new_schema)})
            self.assertEqual(answer.status_code, 200, answer.text)
        history = self.client.get(base + '/history').json()
        self.assertEqual([entry['number'] for entry in history], list(range(12, 2, -1)))
        self.assertEqual(self.client.get(base + '/versions/1').status_code, 404)
        with TestClient(create_app(self.store, self.assistant)) as restarted:
            restarted.cookies.set('schema_session', self.client.cookies.get('schema_session'))
            self.assertEqual(restarted.get(base).json()['revision'], 12)

    def test_access_from_another_account_and_provider_failure(self):
        self.register()
        generated = self.generated()
        base = '/api/schemas/' + generated['id']
        with TestClient(self.app) as stranger:
            self.assertEqual(stranger.get(base).status_code, 401)
            self.assertEqual(stranger.post('/api/register', json=self.account | {
                'login': self.account['login'] + '-b',
            }).status_code, 201)
            self.assertEqual(stranger.get(base).status_code, 404)
            self.assertEqual(stranger.get(base + '/history').status_code, 404)
            self.assertEqual(stranger.put(base, json={'base': 1, 'text': 'true'}).status_code, 404)
            self.assertEqual(stranger.post(base + '/edit', json={'base': 1, 'messages': [CURRENCY]}).status_code, 404)
            self.assertEqual(stranger.post(base + '/versions/1/restore', json={'base': 1}).status_code, 404)
        self.assistant.response = ProviderError('Тайм-аут LLM.')
        result = self.client.post(base + '/edit', json={'base': 1, 'messages': [CURRENCY]})
        self.assertEqual(result.status_code, 502)
        self.assistant.response = {'answer': 'Неверный формат'}
        result = self.client.post(base + '/edit', json={'base': 1, 'messages': [CURRENCY]})
        self.assertEqual(result.status_code, 502)
        self.assertEqual(self.client.get(base).json()['revision'], 1)
        self.assistant.response = None
        self.assertEqual(self.client.post(base + '/edit', json={'base': 1, 'messages': [CURRENCY]}).status_code, 200)

    def test_patch_rfc_operations(self):
        original = {'properties': {'a/b': {'type': 'string'}}}
        updated = apply_patch(original, [
            {'op': 'test', 'path': '/properties/a~1b/type', 'value': 'string'},
            {'op': 'copy', 'from': '/properties/a~1b', 'path': '/properties/copy'},
            {'op': 'move', 'from': '/properties/copy', 'path': '/properties/moved'},
            {'op': 'replace', 'path': '/properties/moved/type', 'value': 'number'},
        ])
        self.assertEqual(updated['properties']['moved']['type'], 'number')
        self.assertNotIn('moved', original['properties'])


if __name__ == '__main__':
    unittest.main()
