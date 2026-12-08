"""SQLite storage for recipes, accounts, preferences, and rankers."""

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, Header, HTTPException, Query, Response

from common import (
    ROOT,
    CalibrationChoice,
    Credentials,
    Reaction,
    Recipe,
    UserID,
    setup,
)

app, config, logger = setup('storage')
database = Path(config['database'])
if not database.is_absolute():
    database = ROOT / database
database.parent.mkdir(parents=True, exist_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat()


def connect():
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return closing(connection)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000)


def token_hash(token):
    return hashlib.sha256(token.encode()).digest()


def issue_session(connection, user_id, username):
    token = secrets.token_urlsafe(32)
    lifetime = config['session_days'] * 86_400
    timestamp = int(time.time())
    connection.execute(
        'DELETE FROM sessions WHERE expires_at <= ?', (timestamp,)
    )
    connection.execute(
        'INSERT INTO sessions (token_hash, user_id, expires_at) '
        'VALUES (?, ?, ?)',
        (token_hash(token), user_id, timestamp + lifetime),
    )
    return {
        'user': {'id': user_id, 'username': username},
        'token': token,
        'expires_in': lifetime,
    }


def fingerprint(recipe):
    raw = json.dumps(recipe, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()


def unpack(row):
    return {'id': row['id'], **json.loads(row['data']), 'created_at': row['created_at']}


def clean_preference(data):
    if data.get('type') == 'reaction':
        reaction = Reaction(**data)
        return {'type': 'reaction', **reaction.model_dump()}
    if data.get('type') == 'calibration':
        choice = CalibrationChoice(**data)
        return {'type': 'calibration', **choice.model_dump()}
    raise HTTPException(422, 'Неизвестный тип предпочтения.')


def insert_recipe(connection, recipe, created_at=None):
    key = fingerprint(recipe)
    connection.execute(
        'INSERT OR IGNORE INTO recipes (fingerprint, data, created_at) VALUES (?, ?, ?)',
        (key, json.dumps(recipe, ensure_ascii=False), created_at or now()),
    )
    return connection.execute(
        'SELECT id FROM recipes WHERE fingerprint=?', (key,)
    ).fetchone()[0]


with connect() as connection, connection:
    connection.execute('BEGIN IMMEDIATE')
    connection.execute("""CREATE TABLE IF NOT EXISTS recipes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fingerprint TEXT NOT NULL UNIQUE,
        data TEXT NOT NULL,
        created_at TEXT NOT NULL)""")
    connection.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        salt BLOB NOT NULL,
        password_hash BLOB NOT NULL)''')
    connection.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS users_username_nocase '
        'ON users (username COLLATE NOCASE)'
    )
    connection.execute('''CREATE TABLE IF NOT EXISTS sessions (
        token_hash BLOB PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        expires_at INTEGER NOT NULL)''')
    connection.execute('''CREATE TABLE IF NOT EXISTS preferences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        data TEXT NOT NULL,
        created_at TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id))''')
    columns = connection.execute('PRAGMA table_info(preferences)').fetchall()
    if not any(column['name'] == 'user_id' for column in columns):
        connection.execute(
            'ALTER TABLE preferences ADD COLUMN user_id INTEGER REFERENCES users(id)'
        )
    connection.execute(
        'CREATE INDEX IF NOT EXISTS preferences_user ON preferences (user_id, id)'
    )
    connection.execute('''CREATE TABLE IF NOT EXISTS rankers (
        user_id INTEGER PRIMARY KEY REFERENCES users(id),
        data TEXT NOT NULL)''')
    connection.execute('''CREATE TABLE IF NOT EXISTS model_versions (
        user_id INTEGER NOT NULL REFERENCES users(id),
        model_id TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (user_id, model_id))''')


@app.post('/auth/register', status_code=201)
def register(credentials: Credentials):
    salt = secrets.token_bytes(16)
    digest = password_hash(credentials.password, salt)
    with connect() as connection, connection:
        cursor = connection.execute(
            'INSERT OR IGNORE INTO users (username, salt, password_hash) '
            'VALUES (?, ?, ?)',
            (credentials.username, salt, digest),
        )
        if not cursor.rowcount:
            raise HTTPException(409, 'Это имя пользователя уже занято.')
        return issue_session(connection, cursor.lastrowid, credentials.username)


@app.post('/auth/login')
def login(credentials: Credentials):
    with connect() as connection, connection:
        user = connection.execute(
            'SELECT * FROM users WHERE username COLLATE NOCASE=?',
            (credentials.username,),
        ).fetchone()
        salt = user['salt'] if user else bytes(16)
        expected = user['password_hash'] if user else bytes(32)
        digest = password_hash(credentials.password, salt)
        if not hmac.compare_digest(expected, digest) or user is None:
            raise HTTPException(401, 'Неверное имя пользователя или пароль.')
        return issue_session(connection, user['id'], user['username'])


@app.get('/auth/session')
def active_session(x_session_token: str = Header()):
    with connect() as connection:
        user = connection.execute(
            'SELECT users.id, users.username FROM sessions '
            'JOIN users ON sessions.user_id=users.id '
            'WHERE sessions.token_hash=? AND sessions.expires_at>?',
            (token_hash(x_session_token), int(time.time())),
        ).fetchone()
    if user is None:
        raise HTTPException(401, 'Войдите в аккаунт.')
    return dict(user)


@app.delete('/auth/session', status_code=204)
def revoke_session(x_session_token: str = Header()):
    with connect() as connection, connection:
        connection.execute(
            'DELETE FROM sessions WHERE token_hash=?',
            (token_hash(x_session_token),),
        )
    return Response(status_code=204)


@app.get('/recipes')
def list_recipes(
    offset: int = Query(0, ge=0), limit: int = Query(1000, ge=1, le=10000)
):
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            'SELECT * FROM recipes ORDER BY id LIMIT ? OFFSET ?', (limit, offset)
        ).fetchall()
    return [unpack(row) for row in rows]


@app.get('/recipes/{recipe_id}')
def get_recipe(recipe_id: int):
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            'SELECT * FROM recipes WHERE id=?', (recipe_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, 'Рецепт не найден.')
    return unpack(row)


@app.post('/recipes', status_code=201)
def create_recipe(data: dict = Body(...)):
    recipe = Recipe(**data).model_dump()
    with closing(sqlite3.connect(database)) as connection:
        before = connection.total_changes
        recipe_id = insert_recipe(connection, recipe)
        created = connection.total_changes > before
        connection.commit()
    if not created:
        raise HTTPException(409, 'Такой рецепт уже загружен.')
    return get_recipe(recipe_id)


@app.put('/recipes/{recipe_id}')
def update_recipe(recipe_id: int, data: dict = Body(...)):
    get_recipe(recipe_id)
    recipe = Recipe(**data).model_dump()
    try:
        with closing(sqlite3.connect(database)) as connection:
            connection.execute(
                'UPDATE recipes SET fingerprint=?, data=? WHERE id=?',
                (
                    fingerprint(recipe),
                    json.dumps(recipe, ensure_ascii=False),
                    recipe_id,
                ),
            )
            connection.commit()
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, 'Такой рецепт уже загружен.') from exc
    return get_recipe(recipe_id)


@app.delete('/recipes/{recipe_id}', status_code=204)
def delete_recipe(recipe_id: int):
    get_recipe(recipe_id)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute('DELETE FROM recipes WHERE id=?', (recipe_id,))
        connection.commit()
    return Response(status_code=204)


@app.get('/preferences')
def list_preferences(
    user_id: UserID,
    offset: int = Query(0, ge=0),
    limit: int = Query(1000, ge=1, le=10000),
):
    with connect() as connection:
        rows = connection.execute(
            'SELECT * FROM preferences WHERE user_id=? '
            'ORDER BY id LIMIT ? OFFSET ?',
            (user_id, limit, offset),
        ).fetchall()
    return [unpack(row) for row in rows]


@app.delete('/preferences', status_code=204)
def delete_preferences(user_id: UserID):
    with connect() as connection, connection:
        connection.execute('DELETE FROM preferences WHERE user_id=?', (user_id,))
        connection.execute('DELETE FROM rankers WHERE user_id=?', (user_id,))
    return Response(status_code=204)


@app.get('/preferences/{preference_id}')
def get_preference(preference_id: int, user_id: UserID):
    with connect() as connection:
        row = connection.execute(
            'SELECT * FROM preferences WHERE id=? AND user_id=?',
            (preference_id, user_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, 'Предпочтение не найдено.')
    return unpack(row)


@app.post('/preferences', status_code=201)
def create_preference(user_id: UserID, data: dict = Body(...)):
    cleaned = clean_preference(data)
    with connect() as connection, connection:
        cursor = connection.execute(
            'INSERT INTO preferences (data, created_at, user_id) '
            'VALUES (?, ?, ?)',
            (json.dumps(cleaned, ensure_ascii=False), now(), user_id),
        )
        row = connection.execute(
            'SELECT * FROM preferences WHERE id=?', (cursor.lastrowid,)
        ).fetchone()
    return unpack(row)


@app.put('/preferences/{preference_id}')
def update_preference(preference_id: int, user_id: UserID, data: dict = Body(...)):
    cleaned = clean_preference(data)
    with connect() as connection, connection:
        cursor = connection.execute(
            'UPDATE preferences SET data=? WHERE id=? AND user_id=?',
            (json.dumps(cleaned, ensure_ascii=False), preference_id, user_id),
        )
        if not cursor.rowcount:
            raise HTTPException(404, 'Предпочтение не найдено.')
        row = connection.execute(
            'SELECT * FROM preferences WHERE id=? AND user_id=?',
            (preference_id, user_id),
        ).fetchone()
    return unpack(row)


@app.delete('/preferences/{preference_id}', status_code=204)
def delete_preference(preference_id: int, user_id: UserID):
    with connect() as connection, connection:
        cursor = connection.execute(
            'DELETE FROM preferences WHERE id=? AND user_id=?',
            (preference_id, user_id),
        )
        if not cursor.rowcount:
            raise HTTPException(404, 'Предпочтение не найдено.')
    return Response(status_code=204)


def save_ranker(connection, user_id, data):
    connection.execute(
        'INSERT INTO rankers (user_id, data) VALUES (?, ?) '
        'ON CONFLICT(user_id) DO UPDATE SET data=excluded.data',
        (user_id, json.dumps(data, ensure_ascii=False)),
    )


@app.get('/ranker')
def get_ranker(user_id: UserID):
    with connect() as connection:
        row = connection.execute(
            'SELECT data FROM rankers WHERE user_id=?', (user_id,)
        ).fetchone()
    return json.loads(row['data']) if row else None


@app.put('/ranker', status_code=204)
def put_ranker(user_id: UserID, data: dict = Body(...)):
    with connect() as connection, connection:
        save_ranker(connection, user_id, data)
    return Response(status_code=204)


@app.get('/model-versions')
def list_model_versions(user_id: UserID):
    with connect() as connection:
        rows = connection.execute(
            'SELECT data FROM model_versions WHERE user_id=? ORDER BY rowid',
            (user_id,),
        ).fetchall()
    return [json.loads(row['data']) for row in rows]


@app.get('/model-versions/{model_id}')
def get_model_version(model_id: str, user_id: UserID):
    with connect() as connection:
        row = connection.execute(
            'SELECT data FROM model_versions WHERE user_id=? AND model_id=?',
            (user_id, model_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, 'Версия модели не найдена.')
    return json.loads(row['data'])


@app.put('/model-versions/{model_id}', status_code=204)
def put_model_version(
    model_id: str, user_id: UserID, activate: bool = False, data: dict = Body(...)
):
    with connect() as connection, connection:
        connection.execute(
            'INSERT INTO model_versions (user_id, model_id, data) '
            'VALUES (?, ?, ?) ON CONFLICT(user_id, model_id) '
            'DO UPDATE SET data=excluded.data',
            (user_id, model_id, json.dumps(data, ensure_ascii=False)),
        )
        if activate:
            save_ranker(connection, user_id, data)
    return Response(status_code=204)
