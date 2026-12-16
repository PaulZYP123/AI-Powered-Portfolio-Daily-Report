"""Stock CRUD API. Access is authenticated with one service bearer token."""
from hashlib import sha256
import logging
import os
import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from api.models import DeleteStocksByEmail, Stock, StockUpdate, SubscriptionDetails, UserID, normalize_ticker
from api.verified_email import authorize_browser
from database.stocks import StocksRepository

app = FastAPI(title='Stock CRUD', version='1.0.0')
unsubscribe_app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
LOG = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
repository = StocksRepository()

def authorize(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    token = os.environ.get('STOCK_CRUD_API_KEY', '')
    if not token:
        raise HTTPException(503, 'API authentication is not configured')
    if credentials is None or not secrets.compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(401, 'Invalid or missing bearer token', headers={'WWW-Authenticate': 'Bearer'})

def get_repository():
    return repository

Repo = Annotated[StocksRepository, Depends(get_repository)]
secured = [Depends(authorize)]


VerifiedEmail = Annotated[str, Depends(authorize_browser)]


@app.middleware('http')
async def no_cache(request: Request, call_next):
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.exception_handler(psycopg.errors.UniqueViolation)
async def duplicate(request, exc):
    return JSONResponse(status_code=409, content={'detail': 'This user already has that ticker'})

@app.exception_handler(psycopg.Error)
@app.exception_handler(OSError)
async def unavailable(request, exc):
    LOG.error('Database operation failed (%s)', type(exc).__name__)
    return JSONResponse(status_code=503, content={'detail': 'Database is unavailable'})

def ticker_key(value):
    try:
        return normalize_ticker(value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

def found(row):
    if row is None:
        raise HTTPException(404, 'Stock subscription not found')
    return row

@app.get('/health')
async def health(repo: Repo):
    await repo.health()
    return {'status': 'ok'}

@app.get('/stocks', response_model=list[Stock], dependencies=secured)
async def list_stocks(repo: Repo, userid: UserID | None = None,
                      limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
    return await repo.list(userid, limit, offset)

@app.post('/stocks', response_model=Stock, status_code=201, dependencies=secured)
async def create_stock(stock: Stock, repo: Repo):
    return await repo.create(stock)

@app.delete('/stocks/by-email', dependencies=secured)
async def delete_stocks_by_email(request: DeleteStocksByEmail, repo: Repo) -> dict[str, int]:
    return {'deleted_count': await repo.delete_by_email(request.email)}

def unsubscribe_page(title, message, *, status_code=200, confirm=False):
    form = '<form method="post"><button type="submit">Unsubscribe</button></form>' if confirm else ''
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title}</title></head><body>'
        '<main style="font:1rem/1.5 system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem">'
        f'<h1>{title}</h1><p>{message}</p>{form}</main></body></html>',
        status_code=status_code,
        headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'},
    )

@app.get('/unsubscribe', response_class=HTMLResponse, include_in_schema=False)
@app.post('/unsubscribe', response_class=HTMLResponse, include_in_schema=False)
@unsubscribe_app.get('/unsubscribe', response_class=HTMLResponse)
@unsubscribe_app.post('/unsubscribe', response_class=HTMLResponse)
async def unsubscribe(request: Request, repo: Repo, token: str = ''):
    secret = os.environ.get('STOCK_UNSUBSCRIBE_SECRET', '')
    if not secret:
        return unsubscribe_page('Unsubscribe unavailable', 'Please try again later.', status_code=503)
    from emailing.unsubscribe import unsubscribe_address

    email = unsubscribe_address(token, secret)
    if not email:
        return unsubscribe_page('Invalid unsubscribe link', 'Open the unsubscribe link from your email.',
                                status_code=400)
    if request.method == 'GET':
        return unsubscribe_page('Unsubscribe from stock watchlist emails',
                                'Confirm to remove all stock subscriptions for this email address.', confirm=True)
    try:
        await repo.delete_by_email(email, trim_stored_email=True)
    except (psycopg.Error, OSError) as exc:
        LOG.error('Unsubscribe failed (%s)', type(exc).__name__)
        return unsubscribe_page('Unsubscribe unavailable', 'Please try again later.', status_code=503, confirm=True)
    return unsubscribe_page('Unsubscribe successful', 'You will no longer receive stock watchlist emails.')

@app.get('/stocks/{userid}/{ticker}', response_model=Stock, dependencies=secured)
async def get_stock(userid: UserID, ticker: str, repo: Repo):
    return found(await repo.get(userid, ticker_key(ticker)))

@app.put('/stocks/{userid}/{ticker}', response_model=Stock, dependencies=secured)
async def update_stock(userid: UserID, ticker: str, stock: StockUpdate, repo: Repo):
    return found(await repo.update(userid, ticker_key(ticker), stock))

@app.delete('/stocks/{userid}/{ticker}', status_code=204, dependencies=secured)
async def delete_stock(userid: UserID, ticker: str, repo: Repo):
    found(await repo.delete(userid, ticker_key(ticker)))
    return Response(status_code=204)


@unsubscribe_app.get('/manage/subscription', response_model=list[Stock])
async def list_my_subscriptions(email: VerifiedEmail, repo: Repo,
                                limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return await repo.list_by_email(email, limit, offset)


@unsubscribe_app.post('/manage/subscription', response_model=Stock, status_code=201)
async def add_my_subscription(details: SubscriptionDetails, email: VerifiedEmail, repo: Repo):
    userid = 'subscriber-' + sha256(email.encode()).hexdigest()
    return await repo.create(Stock(userid=userid, email=email, **details.model_dump()))


@unsubscribe_app.put('/manage/subscription', response_model=Stock)
async def update_my_subscription(userid: UserID, ticker: str, details: SubscriptionDetails,
                                 email: VerifiedEmail, repo: Repo):
    return found(await repo.update_owned(email, userid, ticker_key(ticker), details))


@unsubscribe_app.delete('/manage/subscription', status_code=204)
async def delete_my_subscription(userid: UserID, ticker: str, email: VerifiedEmail, repo: Repo):
    found(await repo.delete_owned(email, userid, ticker_key(ticker)))
    return Response(status_code=204)


unsubscribe_app.middleware('http')(no_cache)
unsubscribe_app.add_exception_handler(psycopg.errors.UniqueViolation, duplicate)
unsubscribe_app.add_exception_handler(psycopg.Error, unavailable)
unsubscribe_app.add_exception_handler(OSError, unavailable)
