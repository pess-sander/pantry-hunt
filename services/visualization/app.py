"""Same-origin GUI with a thin HTTP proxy to the gateway."""

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from common import ROOT, setup

app, config, logger = setup('visualization')
static = ROOT / 'services' / 'visualization' / 'static'
app.mount('/static', StaticFiles(directory=static), name='static')


@app.get('/')
def index():
    return FileResponse(static / 'index.html')


@app.api_route('/api/{path:path}', methods=['GET', 'POST', 'PUT', 'DELETE'])
async def proxy(path: str, request: Request):
    limit = config['max_upload_mb'] * 1024 * 1024 + 65536
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, 'Файл слишком большой, максимум 10 МБ.')
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            response = await client.request(
                request.method,
                f'{config["web_master_url"]}/api/{path}',
                params=request.query_params,
                content=bytes(body),
                headers={'content-type': request.headers.get('content-type', '')},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(504, 'Операция заняла слишком много времени.') from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, 'Главный сервер недоступен.') from exc
    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get('content-type', 'application/json'),
    )
