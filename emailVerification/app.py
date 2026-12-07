"""HTTP service for proving email ownership and issuing browser sessions."""

from ipaddress import ip_address
import logging
import os
import sqlite3
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .mailer import send_verification_email
from .sessions import COOKIE, SESSION_SECONDS, issue_link, redeem_link, revoke_link, revoke_session, session_email


app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
LOG = logging.getLogger(__name__)


def public_origin():
    origin = urlsplit(os.environ.get('EMAIL_VERIFICATION_ORIGIN', ''))
    if origin.scheme != 'https' or not origin.netloc or origin.username is not None or origin.path or origin.query or origin.fragment:
        raise HTTPException(503, 'Email sign-in is unavailable.')
    return f'{origin.scheme}://{origin.netloc}'


def require_same_origin(request: Request):
    if request.headers.get('origin') != public_origin():
        raise HTTPException(403, 'Open the subscription management page to continue.')


class SignIn(BaseModel):
    token: str = Field(min_length=43, max_length=43, pattern=r'^[A-Za-z0-9_-]+$')


class VerificationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    email: str = Field(max_length=254, pattern=r'^[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$')


@app.middleware('http')
async def no_cache(request: Request, call_next):
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.exception_handler(sqlite3.Error)
def state_unavailable(request, exc):
    LOG.error('Verification state is unavailable (%s)', type(exc).__name__)
    return JSONResponse(status_code=503, content={'detail': 'Email sign-in is unavailable.'})


@app.post('/manage/email', status_code=202, dependencies=[Depends(require_same_origin)])
def send_verification(verification: VerificationRequest, request: Request):
    try:
        client = str(ip_address(request.client.host)) if request.client else 'unknown'
    except ValueError:
        client = 'unknown'
    token = issue_link(verification.email, client)
    if token is None:
        raise HTTPException(429, 'Wait a moment before requesting another link.')
    if not send_verification_email(verification.email, f'{public_origin()}/#sign-in={token}'):
        revoke_link(token)
        raise HTTPException(503, 'Could not send the verification email. Please try again later.')
    return Response(status_code=202)


@app.get('/manage/session')
def browser_session_status(request: Request):
    email = session_email(request.cookies.get(COOKIE))
    if email is None:
        raise HTTPException(401, 'Verify your email to continue.')
    return {'email': email}


@app.post('/manage/session', status_code=204, dependencies=[Depends(require_same_origin)])
def browser_sign_in(sign_in: SignIn, request: Request):
    session = redeem_link(sign_in.token)
    if session is None:
        raise HTTPException(401, 'This sign-in link has expired or has already been used.')
    current = request.cookies.get(COOKIE)
    if current:
        revoke_session(current)
    response = Response(status_code=204)
    response.set_cookie(COOKIE, session, max_age=SESSION_SECONDS, path='/manage',
                        secure=True, httponly=True, samesite='strict')
    return response


@app.delete('/manage/session', status_code=204, dependencies=[Depends(require_same_origin)])
def browser_sign_out(request: Request):
    session = request.cookies.get(COOKIE)
    if session:
        revoke_session(session)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path='/manage', secure=True, httponly=True, samesite='strict')
    return response
