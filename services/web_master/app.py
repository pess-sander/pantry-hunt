"""User workflows; the GUI only calls this gateway."""

import re
from typing import Annotated

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
)

from common import (
    INGREDIENTS,
    CalibrationChoice,
    Credentials,
    Inventory,
    Reaction,
    Recipe,
    remote,
    setup,
)

app, config, logger = setup('web_master')
SESSION_COOKIE = 'pantry_session'
SESSION_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
SessionToken = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]


def current_account(token: SessionToken = None):
    if token is None or SESSION_TOKEN.fullmatch(token) is None:
        raise HTTPException(401, 'Войдите в аккаунт.')
    return remote(
        'GET',
        f'{config["storage_url"]}/auth/session',
        headers={'X-Session-Token': token},
    )


def start_session(action, credentials, response):
    session = remote(
        'POST',
        f'{config["storage_url"]}/auth/{action}',
        json=credentials.model_dump(),
    )
    response.set_cookie(
        SESSION_COOKIE,
        session['token'],
        max_age=session['expires_in'],
        httponly=True,
        secure=config['secure_cookie'],
        samesite='strict',
    )
    return session['user']


@app.post('/api/auth/register', status_code=201)
def register(credentials: Credentials, response: Response):
    return start_session('register', credentials, response)


@app.post('/api/auth/login')
def login(credentials: Credentials, response: Response):
    return start_session('login', credentials, response)


Account = Annotated[dict, Depends(current_account)]
router = APIRouter(prefix='/api', dependencies=[Depends(current_account)])


@app.get('/api/auth/me')
def me(account: Account):
    return account


@app.post('/api/auth/logout', status_code=204)
def logout(token: SessionToken = None):
    if token and SESSION_TOKEN.fullmatch(token):
        remote(
            'DELETE',
            f'{config["storage_url"]}/auth/session',
            headers={'X-Session-Token': token},
        )
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        secure=config['secure_cookie'],
        samesite='strict',
    )
    return response


def ml_request(account, method, path, **kwargs):
    return remote(
        method,
        f'{config["ml_url"]}/{path}',
        headers={'X-User-ID': str(account['id'])},
        **kwargs,
    )


@router.get('/ingredients')
def ingredients():
    return sorted(INGREDIENTS)


@router.post('/ingest')
def ingest(offset: int = Query(0, ge=0), limit: int = Query(1000, ge=1, le=1000)):
    return remote(
        'POST',
        f'{config["collector_url"]}/ingest',
        params={'offset': offset, 'limit': limit},
    )


@router.post('/recipes/import')
def import_recipes(file: UploadFile = File(...)):
    raw = file.file.read(config['max_upload_mb'] * 1024 * 1024 + 1)
    if len(raw) > config['max_upload_mb'] * 1024 * 1024:
        raise HTTPException(413, 'Файл рецептов слишком большой.')
    return remote(
        'POST',
        f'{config["collector_url"]}/import',
        files={'file': (file.filename or 'recipes.json', raw, 'application/json')},
    )


@router.post('/models')
def create_model(account: Account):
    return ml_request(account, 'POST', 'models')


@router.post('/models/{model_id}/train')
def train_model(model_id: str, account: Account):
    if not model_id.isalnum():
        raise HTTPException(422, 'Некорректный ID модели.')
    return ml_request(account, 'POST', f'models/{model_id}/train')


@router.get('/models')
def models(account: Account):
    return ml_request(account, 'GET', 'summary')


@router.post('/model/reset')
def reset_model(account: Account):
    return ml_request(account, 'POST', 'reset')


@router.post('/detect')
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


@router.post('/recommend')
def recommend(inventory: Inventory, account: Account):
    return ml_request(
        account, 'POST', 'recommend', json=inventory.model_dump()
    )


@router.post('/feedback')
def feedback(reaction: Reaction, account: Account):
    return ml_request(account, 'POST', 'feedback', json=reaction.model_dump())


@router.get('/calibration')
def calibration(account: Account):
    return ml_request(account, 'GET', 'calibration')


@router.post('/calibration')
def calibrate(choice: CalibrationChoice, account: Account):
    return ml_request(account, 'POST', 'calibration', json=choice.model_dump())


@router.get('/recipes')
def recipes():
    return remote('GET', f'{config["storage_url"]}/recipes')


@router.post('/recipes', status_code=201)
def add_recipe(recipe: Recipe):
    return remote('POST', f'{config["storage_url"]}/recipes', json=recipe.model_dump())


@router.put('/recipes/{recipe_id}')
def edit_recipe(recipe_id: int, recipe: Recipe):
    return remote(
        'PUT', f'{config["storage_url"]}/recipes/{recipe_id}', json=recipe.model_dump()
    )


@router.delete('/recipes/{recipe_id}', status_code=204)
def delete_recipe(recipe_id: int):
    remote('DELETE', f'{config["storage_url"]}/recipes/{recipe_id}')


app.include_router(router)
