"""Same-origin GUI with native authentication forms and a gateway proxy."""

from html import escape
from string import Template

import httpx
from fastapi import Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from common import ROOT, setup

app, config, logger = setup('visualization')
static = ROOT / 'services' / 'visualization' / 'static'
app.mount('/static', StaticFiles(directory=static), name='static')
before_auth, auth_form, after_auth = (static / 'index.html').read_text(
    encoding='utf-8'
).split('<!-- AUTH FORM -->')


def render_page(
    *, registering=False, account='', username='', error='', status=200
):
    markup = before_auth + ('' if account else auth_form) + after_auth
    mode = 'register' if registering else 'login'
    html = Template(markup).substitute(
        guest_only_hidden='' if account else ' hidden',
        account_name=escape(account),
        auth_title='Регистрация' if registering else 'Добро пожаловать!',
        form_id=f'{mode}-form',
        form_action=f'/{mode}',
        username_id=f'{mode}-username',
        username=escape(username),
        password_id='new-password' if registering else 'current-password',
        error_hidden='' if error else ' hidden',
        error=escape(error),
        submit_text='Зарегистрироваться' if registering else 'Войти',
        alternate_url='/' if registering else '/register',
        alternate_text='Уже есть аккаунт' if registering else 'Создать аккаунт',
    )
    return HTMLResponse(
        html, status_code=status, headers={'Cache-Control': 'no-store'}
    )


async def gateway_request(request, path, *, headers=None, **kwargs):
    headers = {} if headers is None else headers
    if 'cookie' in request.headers:
        headers['cookie'] = request.headers['cookie']
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            return await client.request(
                request.method,
                f'{config["web_master_url"]}/api/{path}',
                headers=headers,
                **kwargs,
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(504, 'Операция заняла слишком много времени.') from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, 'Главный сервер недоступен.') from exc


def copy_cookies(source, target):
    for cookie in source.headers.get_list('set-cookie'):
        target.headers.append('set-cookie', cookie)
    return target


@app.get('/')
@app.get('/login')
@app.get('/register')
async def index(request: Request):
    registering = request.url.path == '/register'
    if 'pantry_session' not in request.cookies:
        return render_page(registering=registering)
    try:
        session = await gateway_request(request, 'auth/me')
    except HTTPException as exc:
        return render_page(
            registering=registering, error=exc.detail, status=exc.status_code
        )
    if session.is_success:
        if request.url.path != '/':
            return RedirectResponse('/', status_code=303)
        return render_page(account=session.json()['username'])
    if session.status_code == 401:
        return render_page(registering=registering)
    return render_page(
        registering=registering,
        error='Не удалось проверить сессию. Повторите попытку.',
        status=session.status_code,
    )


@app.post('/login')
@app.post('/register')
async def submit_auth(
    request: Request, username: str = Form(''), password: str = Form('')
):
    origin = request.headers.get('origin')
    if (
        origin is not None
        and origin != f'{request.url.scheme}://{request.url.netloc}'
    ):
        raise HTTPException(403, 'Запрос с другого сайта отклонён.')
    registering = request.url.path == '/register'
    action = 'register' if registering else 'login'
    try:
        response = await gateway_request(
            request,
            f'auth/{action}',
            json={'username': username, 'password': password},
        )
    except HTTPException as exc:
        return render_page(
            registering=registering,
            username=username[:32],
            error=exc.detail,
            status=exc.status_code,
        )
    if response.is_success:
        redirect = RedirectResponse(
            '/', status_code=303, headers={'Cache-Control': 'no-store'}
        )
        return copy_cookies(response, redirect)

    error = 'Не удалось отправить форму. Повторите попытку.'
    try:
        detail = response.json().get('detail')
        if isinstance(detail, str):
            error = detail
    except ValueError:
        pass
    return render_page(
        registering=registering,
        username=username[:32],
        error=error,
        status=response.status_code,
    )


@app.api_route('/api/{path:path}', methods=['GET', 'POST', 'PUT', 'DELETE'])
async def proxy(path: str, request: Request):
    limit = config['max_upload_mb'] * 1024 * 1024 + 65536
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, 'Файл слишком большой, максимум 10 МБ.')
    response = await gateway_request(
        request,
        path,
        params=request.query_params,
        content=bytes(body),
        headers={'content-type': request.headers.get('content-type', '')},
    )
    result = Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get('content-type', 'application/json'),
    )
    return copy_cookies(response, result)
