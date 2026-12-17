"""HTTP API и раздача собранного React-интерфейса по тому же адресу."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import secrets
import time
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import jsonpatch
from pydantic import BaseModel, Field, StringConstraints

from . import auth
from .assistant import ProviderError, configured_assistant, verify_reply
from .schema import apply_patch, check_schema, parse
from .store import Conflict, Missing, Store

ROOT = Path(__file__).resolve().parent
COOKIE = 'schema_session'
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Credentials(BaseModel):
    login: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=32,
                                            pattern=r'^[A-Za-z0-9_.-]+$')]
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class TextInput(BaseModel):
    text: str = Field(max_length=180_000)


class Generation(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=90)]
    messages: list[Prompt] = Field(min_length=1, max_length=8)


class BasedOn(BaseModel):
    base: int = Field(ge=1)


class Edit(BasedOn):
    messages: list[Prompt] = Field(min_length=1, max_length=8)


class Manual(BasedOn, TextInput):
    pass


def create_app(store=None, assistant=None):
    """Сконфигурировать приложение. В тестах можно передать БД и имитатор API."""
    store = store if store is not None else Store(os.getenv(
        'DATABASE_URL', str(ROOT.parent / 'data' / 'schema.sqlite3')
    ))
    assistant = assistant if assistant is not None else configured_assistant()
    secure_cookie = os.getenv('SECURE_COOKIE') == '1'

    @asynccontextmanager
    async def lifespan(_app):
        store.initialize()
        yield

    app = FastAPI(title='AI JSON Schema Generator', version='1.0.0', lifespan=lifespan)

    @app.middleware('http')
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, error):
        field = error.errors()[0]['loc'][-1]
        messages = {
            'login': 'Логин должен содержать 3–32 латинских символа, цифры, точку, дефис или подчёркивание.',
            'password': 'Пароль должен содержать от 8 до 128 символов.',
            'title': 'Введите название схемы длиной до 90 символов.',
            'messages': 'Введите сообщение длиной до 4000 символов. Допускается до 8 сообщений на запрос.',
        }
        return JSONResponse({'detail': messages.get(field, 'Проверьте заполнение полей запроса.')}, status_code=422)

    @app.exception_handler(Missing)
    async def missing(_request, _error):
        return JSONResponse({'detail': 'Схема или версия недоступна.'}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request, _error):
        return JSONResponse({'detail': 'У схемы появилась новая версия. Откройте актуальную версию и повторите правку.'},
                            status_code=409)

    @app.exception_handler(ValueError)
    async def invalid_value(_request, error):
        return JSONResponse({'detail': str(error)}, status_code=422)

    @app.exception_handler(ProviderError)
    async def provider_error(_request, error):
        return JSONResponse({'detail': str(error)}, status_code=502)

    def signed_in(request: Request):
        token = request.cookies.get(COOKIE, '')
        account = store.session_account(auth.token_hash(token)) if token else None
        if account is None:
            raise HTTPException(401, 'Войдите в аккаунт.')
        return account

    def start_session(response, account_id, login):
        token = secrets.token_urlsafe(32)
        store.add_session(auth.token_hash(token), account_id, int(time.time()) + auth.SESSION_SECONDS)
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_SECONDS, httponly=True,
                            secure=secure_cookie, samesite='strict')
        return {'login': login, 'mode': assistant.mode}

    @app.get('/api/status')
    def status():
        return {'mode': assistant.mode}

    @app.post('/api/register', status_code=201)
    def register(body: Credentials, response: Response):
        login = body.login.lower()
        account_id = store.register(login, auth.hash_password(body.password))
        if account_id is None:
            raise HTTPException(409, 'Такой логин уже зарегистрирован.')
        return start_session(response, account_id, login)

    @app.post('/api/login')
    def login(body: Credentials, response: Response):
        account = store.account(body.login.lower())
        if not auth.verify_password(body.password, account['password_hash'] if account else None):
            raise HTTPException(401, 'Неверный логин или пароль.')
        return start_session(response, account['id'], account['login'])

    @app.get('/api/me')
    def me(account=Depends(signed_in)):
        return {'login': account['login'], 'mode': assistant.mode}

    @app.post('/api/logout', status_code=204)
    def logout(request: Request, response: Response):
        token = request.cookies.get(COOKIE)
        if token:
            store.remove_session(auth.token_hash(token))
        response.delete_cookie(COOKIE, secure=secure_cookie, httponly=True, samesite='strict')

    @app.get('/api/schemas')
    def listing(account=Depends(signed_in)):
        return store.list_schemas(account['id'])

    @app.post('/api/schemas/generate')
    def generate(body: Generation, account=Depends(signed_in)):
        result = verify_reply(assistant.ask('generate', body.messages), 'schema')
        if 'questions' in result:
            return result
        content = check_schema(result['schema'])
        schema_id = store.create(account['id'], body.title, '\n'.join(body.messages), content)
        return store.get_version(account['id'], schema_id)

    @app.post('/api/validate')
    def validate(body: TextInput, _account=Depends(signed_in)):
        check_schema(parse(body.text))
        return {'valid': True}

    @app.get('/api/schemas/{schema_id}')
    def schema(schema_id: str, account=Depends(signed_in)):
        return store.get_version(account['id'], schema_id)

    @app.get('/api/schemas/{schema_id}/history')
    def history(schema_id: str, account=Depends(signed_in)):
        return store.history(account['id'], schema_id)

    @app.get('/api/schemas/{schema_id}/versions/{number}')
    def version(schema_id: str, number: int, account=Depends(signed_in)):
        return store.get_version(account['id'], schema_id, number)

    def current(owner, schema_id, base):
        snapshot = store.get_version(owner, schema_id)
        if snapshot['revision'] != base:
            raise Conflict
        return snapshot['content']

    @app.post('/api/schemas/{schema_id}/edit')
    def edit(schema_id: str, body: Edit, account=Depends(signed_in)):
        owner = account['id']
        source = current(owner, schema_id, body.base)
        result = verify_reply(assistant.ask('edit', body.messages, source), 'patch')
        if 'questions' in result:
            return result
        patch = result['patch']
        content = apply_patch(source, patch)
        return store.append(owner, schema_id, body.base, content, 'chat', '\n'.join(body.messages), patch)

    @app.put('/api/schemas/{schema_id}')
    def save(schema_id: str, body: Manual, account=Depends(signed_in)):
        owner = account['id']
        source = current(owner, schema_id, body.base)
        content = check_schema(parse(body.text))
        patch = jsonpatch.make_patch(source, content).patch
        if not patch:
            raise HTTPException(400, 'В схеме нет изменений.')
        return store.append(owner, schema_id, body.base, content, 'manual', 'Правка в JSON-редакторе', patch)

    @app.post('/api/schemas/{schema_id}/versions/{number}/restore')
    def restore(schema_id: str, number: int, body: BasedOn, account=Depends(signed_in)):
        owner = account['id']
        source = current(owner, schema_id, body.base)
        content = check_schema(store.get_version(owner, schema_id, number)['content'])
        return store.append(owner, schema_id, body.base, content, 'restore',
                            f'Восстановление версии {number}', jsonpatch.make_patch(source, content).patch)

    static = ROOT / 'static'
    if (static / 'assets').is_dir():
        app.mount('/assets', StaticFiles(directory=static / 'assets'), name='assets')

    @app.get('/', include_in_schema=False)
    def index():
        if not (static / 'index.html').is_file():
            raise HTTPException(503, 'Сначала соберите интерфейс командой npm run build в папке frontend.')
        return FileResponse(static / 'index.html')

    return app


app = create_app()
