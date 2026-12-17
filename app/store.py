"""Хранилище аккаунтов, сеансов, схем и неизменяемых снимков версий."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from .schema import dump, parse

VERSION_LIMIT = 10

TABLES = (
    """CREATE TABLE IF NOT EXISTS accounts (
        id TEXT PRIMARY KEY, login TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
        expires BIGINT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS schemas (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES accounts(id),
        title TEXT NOT NULL, revision INTEGER NOT NULL, updated TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS owner_schemas ON schemas(owner_id, updated)""",
    """CREATE TABLE IF NOT EXISTS versions (
        schema_id TEXT NOT NULL REFERENCES schemas(id), number INTEGER NOT NULL,
        author_id TEXT NOT NULL REFERENCES accounts(id), created TEXT NOT NULL,
        kind TEXT NOT NULL, note TEXT NOT NULL, patch TEXT, content TEXT NOT NULL,
        PRIMARY KEY (schema_id, number)
    )""",
)


class Missing(Exception):
    """Указанный ресурс недоступен текущему пользователю."""


class Conflict(Exception):
    """Загруженная версия больше не является текущей."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Connection:
    """Подставить синтаксис параметров выбранного DB-API драйвера."""

    def __init__(self, raw, postgres: bool):
        self.raw = raw
        self.postgres = postgres

    def execute(self, sql, args=()):
        return self.raw.execute(sql.replace('?', '%s') if self.postgres else sql, args)


class Store:
    """Изолировать SQL и транзакционные границы от HTTP-обработчиков."""

    def __init__(self, location: str):
        self.location = location
        self.postgres = location.startswith(('postgresql://', 'postgres://'))

    @contextmanager
    def connect(self):
        if self.postgres:
            import psycopg
            from psycopg.rows import dict_row

            raw = psycopg.connect(self.location, row_factory=dict_row, connect_timeout=5)
        else:
            raw = sqlite3.connect(self.location, timeout=5)
            raw.row_factory = sqlite3.Row
            raw.execute('PRAGMA foreign_keys = ON')
        try:
            yield Connection(raw, self.postgres)
            raw.commit()
        except BaseException:
            raw.rollback()
            raise
        finally:
            raw.close()

    def initialize(self):
        if not self.postgres:
            Path(self.location).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            if not self.postgres:
                db.execute('PRAGMA journal_mode = WAL')
            for statement in TABLES:
                db.execute(statement)

    def register(self, login, password_hash):
        account_id = uuid4().hex
        with self.connect() as db:
            result = db.execute(
                'INSERT INTO accounts VALUES (?, ?, ?) ON CONFLICT(login) DO NOTHING',
                (account_id, login, password_hash),
            )
            return account_id if result.rowcount == 1 else None

    def account(self, login):
        with self.connect() as db:
            return db.execute('SELECT * FROM accounts WHERE login = ?', (login,)).fetchone()

    def add_session(self, token_hash, account_id, expires):
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE expires <= ?', (int(time.time()),))
            db.execute('INSERT INTO sessions VALUES (?, ?, ?)', (token_hash, account_id, expires))

    def remove_session(self, token_hash):
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE token_hash = ?', (token_hash,))

    def session_account(self, token_hash):
        with self.connect() as db:
            return db.execute(
                """SELECT a.id, a.login FROM accounts a JOIN sessions s ON a.id = s.account_id
                   WHERE s.token_hash = ? AND s.expires > ?""",
                (token_hash, int(time.time())),
            ).fetchone()

    def list_schemas(self, owner):
        with self.connect() as db:
            rows = db.execute(
                'SELECT id, title, revision, updated FROM schemas WHERE owner_id = ? ORDER BY updated DESC',
                (owner,),
            ).fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def _insert_version(db, schema_id, revision, author, created, kind, note, patch, content):
        db.execute(
            """INSERT INTO versions
               (schema_id, number, author_id, created, kind, note, patch, content)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (schema_id, revision, author, created, kind, note,
             dump(patch) if patch is not None else None, dump(content)),
        )

    def create(self, owner, title, note, content):
        schema_id, created = uuid4().hex, now()
        with self.connect() as db:
            db.execute('INSERT INTO schemas VALUES (?, ?, ?, ?, ?)', (schema_id, owner, title, 1, created))
            self._insert_version(db, schema_id, 1, owner, created, 'generate', note, None, content)
        return schema_id

    def get_version(self, owner, schema_id, number=None):
        """Считать конкретную версию или текущий снимок одним запросом."""
        version_condition = 'v.number = s.revision' if number is None else 'v.number = ?'
        args = (owner, schema_id) if number is None else (owner, schema_id, number)
        with self.connect() as db:
            row = db.execute(
                f"""SELECT s.id, s.title, s.revision, v.number, v.content FROM schemas s
                    JOIN versions v ON s.id = v.schema_id
                    WHERE s.owner_id = ? AND s.id = ? AND {version_condition}""", args,
            ).fetchone()
            if row is None:
                raise Missing
            return dict(row) | {'content': parse(row['content'])}

    def history(self, owner, schema_id):
        with self.connect() as db:
            rows = db.execute(
                """SELECT v.number, v.created, v.kind, v.note, v.patch, a.login AS author
                   FROM schemas s JOIN versions v ON s.id = v.schema_id
                   JOIN accounts a ON a.id = v.author_id
                   WHERE s.owner_id = ? AND s.id = ? ORDER BY v.number DESC""",
                (owner, schema_id),
            ).fetchall()
            if not rows:
                raise Missing
            return [dict(row) | {'patch': parse(row['patch']) if row['patch'] else None} for row in rows]

    def append(self, owner, schema_id, base, content, kind, note, patch=None):
        """Сохранить версию, если исходная ревизия актуальна. Обновить глубину истории."""
        revision, created = base + 1, now()
        with self.connect() as db:
            updated = db.execute(
                """UPDATE schemas SET revision = ?, updated = ?
                   WHERE id = ? AND owner_id = ? AND revision = ?""",
                (revision, created, schema_id, owner, base),
            )
            if updated.rowcount != 1:
                if db.execute('SELECT id FROM schemas WHERE id = ? AND owner_id = ?',
                              (schema_id, owner)).fetchone() is None:
                    raise Missing
                raise Conflict
            self._insert_version(db, schema_id, revision, owner, created, kind, note, patch, content)
            db.execute('DELETE FROM versions WHERE schema_id = ? AND number <= ?',
                       (schema_id, revision - VERSION_LIMIT))
        return {'id': schema_id, 'revision': revision, 'number': revision, 'content': content}
