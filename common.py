"""Small shared HTTP, validation, and ingredient conventions."""

import logging
import os
from pathlib import Path
from typing import Annotated

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

ROOT = Path(__file__).resolve().parent
with (ROOT / 'data' / 'ingredients.yaml').open(encoding='utf-8') as stream:
    INGREDIENTS = yaml.safe_load(stream)


def normalize(items):
    """Keep complete ingredient phrases as tags; never use substring matches."""
    normalized = []
    for item in items:
        item = ' '.join(item.strip().lower().replace('ё', 'е').split())
        if item:
            normalized.append(item)
    return sorted(set(normalized))


class Recipe(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    ingredients: list[str] = Field(min_length=1, max_length=60)
    instructions: str = Field(min_length=1, max_length=10000)
    cooking_time: int = Field(default=30, ge=1, le=1440)

    @field_validator('ingredients')
    @classmethod
    def clean_ingredients(cls, value):
        value = normalize(value)
        if not value or any(len(item) > 100 for item in value):
            raise ValueError('Укажите ингредиенты длиной до 100 символов.')
        return value

    @field_validator('name', 'instructions')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Поле не должно быть пустым.')
        return value.strip()


class Inventory(BaseModel):
    ingredients: list[str] = Field(min_length=1, max_length=100)
    top_k: int = Field(default=5, ge=1, le=30)

    @field_validator('ingredients')
    @classmethod
    def clean_ingredients(cls, value):
        value = normalize(value)
        if not value or any(len(item) > 100 for item in value):
            raise ValueError('Укажите список продуктов.')
        return value


class Reaction(BaseModel):
    recipe_id: int = Field(gt=0)
    liked: bool


class CalibrationChoice(BaseModel):
    preferred_recipe_id: int = Field(gt=0)
    rejected_recipe_id: int = Field(gt=0)


class Credentials(BaseModel):
    username: str = Field(
        min_length=3, max_length=32, pattern=r'^[a-zA-Z0-9_-]+$'
    )
    password: str = Field(min_length=8, max_length=128)

    @field_validator('username')
    @classmethod
    def normalize_username(cls, value):
        return value.lower()


UserID = Annotated[int, Header(alias='X-User-ID', gt=0)]


def setup(service):
    with (ROOT / 'services' / service / 'config.yaml').open(encoding='utf-8') as stream:
        config = yaml.safe_load(stream)
    for key in config:
        if key.upper() in os.environ:
            config[key] = yaml.safe_load(os.environ[key.upper()])
    log_dir = Path(os.environ.get('LOG_DIR', ROOT / 'runtime' / 'logs'))
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(service)
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(log_dir / f'{service}.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
    app = FastAPI(title=f'Pantry Hunt — {service}')

    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def invalid_record(
        request: Request, exc: ValidationError | RequestValidationError
    ):
        if (
            isinstance(exc, RequestValidationError)
            and '/auth/' not in request.url.path
        ):
            return await request_validation_exception_handler(request, exc)
        return JSONResponse(
            status_code=422,
            content={
                'detail': 'Некорректная запись: проверьте обязательные поля и значения.'
            },
        )

    @app.middleware('http')
    async def log_request(request: Request, call_next):
        origin = request.headers.get('origin')
        public_api = request.url.path.startswith('/api/')
        if (
            public_api
            and request.method in {'POST', 'PUT', 'DELETE'}
            and origin is not None
            and origin != f'{request.url.scheme}://{request.url.netloc}'
        ):
            return JSONResponse(
                {'detail': 'Запрос с другого сайта отклонён.'}, status_code=403
            )
        response = await call_next(request)
        if public_api:
            response.headers['Cache-Control'] = 'no-store'
        logger.info(
            '%s %s %s %s',
            request.method,
            request.url.path,
            request.url.query,
            response.status_code,
        )
        return response

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        logger.error(
            'Request failed: %s',
            request.url.path,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return JSONResponse(
            status_code=500,
            content={
                'detail': 'Внутренняя ошибка сервиса. Подробности записаны в журнал.'
            },
        )

    return app, config, logger


def remote(method, url, **kwargs):
    timeout = kwargs.pop('timeout', 120)
    try:
        response = httpx.request(method, url, timeout=timeout, **kwargs)
    except httpx.TimeoutException as exc:
        raise HTTPException(504, 'Сервис не ответил вовремя.') from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, 'Не удалось связаться с сервисом.') from exc
    if response.is_error:
        try:
            detail = response.json().get('detail', 'Ошибка зависимого сервиса.')
        except ValueError:
            detail = 'Ошибка зависимого сервиса.'
        raise HTTPException(response.status_code, detail)
    if response.status_code == 204:
        return None
    return response.json()
