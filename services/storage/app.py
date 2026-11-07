"""SQLite storage with separate recipe and preference tables."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, HTTPException, Query, Response

from common import ROOT, CalibrationChoice, Reaction, Recipe, setup

app, config, logger = setup('storage')
database = Path(config['database'])
if not database.is_absolute():
    database = ROOT / database
database.parent.mkdir(parents=True, exist_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat()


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


with closing(sqlite3.connect(database)) as connection:
    connection.row_factory = sqlite3.Row
    connection.execute("""CREATE TABLE IF NOT EXISTS recipes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fingerprint TEXT NOT NULL UNIQUE,
        data TEXT NOT NULL,
        created_at TEXT NOT NULL)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS preferences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        data TEXT NOT NULL,
        created_at TEXT NOT NULL)""")
    connection.commit()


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
    offset: int = Query(0, ge=0), limit: int = Query(1000, ge=1, le=10000)
):
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            'SELECT * FROM preferences ORDER BY id LIMIT ? OFFSET ?', (limit, offset)
        ).fetchall()
    return [unpack(row) for row in rows]


@app.delete('/preferences', status_code=204)
def delete_preferences():
    with closing(sqlite3.connect(database)) as connection:
        connection.execute('DELETE FROM preferences')
        connection.commit()
    return Response(status_code=204)


@app.get('/preferences/{preference_id}')
def get_preference(preference_id: int):
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            'SELECT * FROM preferences WHERE id=?', (preference_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, 'Предпочтение не найдено.')
    return unpack(row)


@app.post('/preferences', status_code=201)
def create_preference(data: dict = Body(...)):
    cleaned = clean_preference(data)
    with closing(sqlite3.connect(database)) as connection:
        cursor = connection.execute(
            'INSERT INTO preferences (data, created_at) VALUES (?, ?)',
            (json.dumps(cleaned, ensure_ascii=False), now()),
        )
        connection.commit()
    return get_preference(cursor.lastrowid)


@app.put('/preferences/{preference_id}')
def update_preference(preference_id: int, data: dict = Body(...)):
    get_preference(preference_id)
    cleaned = clean_preference(data)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            'UPDATE preferences SET data=? WHERE id=?',
            (json.dumps(cleaned, ensure_ascii=False), preference_id),
        )
        connection.commit()
    return get_preference(preference_id)


@app.delete('/preferences/{preference_id}', status_code=204)
def delete_preference(preference_id: int):
    get_preference(preference_id)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute('DELETE FROM preferences WHERE id=?', (preference_id,))
        connection.commit()
    return Response(status_code=204)
