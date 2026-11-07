"""User workflows; the GUI only calls this gateway."""

from fastapi import File, HTTPException, Query, UploadFile

from common import (
    INGREDIENTS,
    CalibrationChoice,
    Inventory,
    Reaction,
    Recipe,
    remote,
    setup,
)

app, config, logger = setup('web_master')


@app.get('/api/ingredients')
def ingredients():
    return sorted(INGREDIENTS)


@app.post('/api/ingest')
def ingest(offset: int = Query(0, ge=0), limit: int = Query(1000, ge=1, le=1000)):
    return remote(
        'POST',
        f'{config["collector_url"]}/ingest',
        params={'offset': offset, 'limit': limit},
    )


@app.post('/api/recipes/import')
def import_recipes(file: UploadFile = File(...)):
    raw = file.file.read(config['max_upload_mb'] * 1024 * 1024 + 1)
    if len(raw) > config['max_upload_mb'] * 1024 * 1024:
        raise HTTPException(413, 'Файл рецептов слишком большой.')
    return remote(
        'POST',
        f'{config["collector_url"]}/import',
        files={'file': (file.filename or 'recipes.json', raw, 'application/json')},
    )


@app.post('/api/models')
def create_model():
    return remote('POST', f'{config["ml_url"]}/models')


@app.post('/api/models/{model_id}/train')
def train_model(model_id: str):
    return remote('POST', f'{config["ml_url"]}/models/{model_id}/train')


@app.get('/api/models')
def models():
    return remote('GET', f'{config["ml_url"]}/summary')


@app.post('/api/model/reset')
def reset_model():
    return remote('POST', f'{config["ml_url"]}/reset')


@app.post('/api/detect')
def detect(file: UploadFile = File(...)):
    raw = file.file.read(config['max_upload_mb'] * 1024 * 1024 + 1)
    if len(raw) > config['max_upload_mb'] * 1024 * 1024:
        raise HTTPException(413, 'Фото слишком большое, максимум 10 МБ.')
    return remote(
        'POST',
        f'{config["ml_url"]}/predict',
        files={
            'file': ('upload.jpg', raw, file.content_type or 'application/octet-stream')
        },
    )


@app.post('/api/recommend')
def recommend(inventory: Inventory):
    return remote('POST', f'{config["ml_url"]}/recommend', json=inventory.model_dump())


@app.post('/api/feedback')
def feedback(reaction: Reaction):
    return remote('POST', f'{config["ml_url"]}/feedback', json=reaction.model_dump())


@app.get('/api/calibration')
def calibration():
    return remote('GET', f'{config["ml_url"]}/calibration')


@app.post('/api/calibration')
def calibrate(choice: CalibrationChoice):
    return remote('POST', f'{config["ml_url"]}/calibration', json=choice.model_dump())


@app.get('/api/recipes')
def recipes():
    return remote('GET', f'{config["storage_url"]}/recipes')


@app.post('/api/recipes', status_code=201)
def add_recipe(recipe: Recipe):
    return remote('POST', f'{config["storage_url"]}/recipes', json=recipe.model_dump())


@app.put('/api/recipes/{recipe_id}')
def edit_recipe(recipe_id: int, recipe: Recipe):
    return remote(
        'PUT', f'{config["storage_url"]}/recipes/{recipe_id}', json=recipe.model_dump()
    )


@app.delete('/api/recipes/{recipe_id}', status_code=204)
def delete_recipe(recipe_id: int):
    remote('DELETE', f'{config["storage_url"]}/recipes/{recipe_id}')
