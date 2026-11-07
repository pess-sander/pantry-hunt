"""Load recipe batches from the bundled or an uploaded JSON file."""

import json
from pathlib import Path

from fastapi import File, HTTPException, Query, UploadFile

from common import ROOT, Recipe, remote, setup

app, config, logger = setup('collector')


def store_recipes(records):
    prepared = []
    for record in records:
        if not isinstance(record, dict):
            raise HTTPException(422, 'Каждый рецепт должен быть JSON-объектом.')
        recipe = Recipe(**record).model_dump()
        prepared.append(recipe)
    counts = {'created': 0, 'skipped': 0}
    for recipe in prepared:
        try:
            remote('POST', f'{config["storage_url"]}/recipes', json=recipe)
            counts['created'] += 1
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            counts['skipped'] += 1
    return counts


@app.get('/batch/recipes')
def batch(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000)):
    path = Path(config['manifest_path'])
    if not path.is_absolute():
        path = ROOT / path
    try:
        records = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise HTTPException(404, 'Файл рецептов не найден.') from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(503, 'Не удалось прочитать файл рецептов.') from exc
    return {'items': records[offset : offset + limit], 'total': len(records)}


@app.post('/ingest')
def ingest(offset: int = Query(0, ge=0), limit: int = Query(1000, ge=1, le=1000)):
    result = store_recipes(batch(offset, limit)['items'])
    logger.info('Bundled recipes offset=%s limit=%s result=%s', offset, limit, result)
    return {'recipes': result}


@app.post('/import')
def import_file(file: UploadFile = File(...)):
    raw = file.file.read(config['max_upload_mb'] * 1024 * 1024 + 1)
    if len(raw) > config['max_upload_mb'] * 1024 * 1024:
        raise HTTPException(413, 'Файл рецептов слишком большой.')
    try:
        records = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(422, 'Нужен корректный JSON-файл в UTF-8.') from exc
    if not isinstance(records, list) or not 1 <= len(records) <= 1000:
        raise HTTPException(422, 'JSON должен содержать массив из 1–1000 рецептов.')
    result = store_recipes(records)
    logger.info('Imported recipe file=%s result=%s', file.filename, result)
    return {'recipes': result}
