"""POLITEX backend. Run: uvicorn app.main:app --reload --port 8080"""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import HTTPException, RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (ai, alerts, audit, auth, chat, complaints, constituency, dashboard, documents, events,
                            expenses, families,
                            health, imports, masters, notifications, privacy, reference, reports, super_data, voter_roll,
                            work_done)
from app.core.auth import current_user
from app.core.config import get_settings
from app.core.db import DatabaseUnavailable
from app.core.errors import ApiProblem
from app.core.purpose import PurposeMiddleware
from app.core.tenancy import TenantMiddleware, UnknownTenant
from app.services import alert_job, doc_reader

ERROR_CODES = {404: 'NOT_FOUND', 405: 'NOT_ALLOWED', 413: 'TOO_LARGE', 501: 'READ_ONLY', 503: 'UNAVAILABLE'}

logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')


@asynccontextmanager
async def lifespan(_: FastAPI):
    alert_job.start()
    documents.bind_loop()
    doc_reader.recover_interrupted()
    yield
    alert_job.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title='POLITEX API', version='0.1.0', docs_url='/api/docs', openapi_url='/api/openapi.json',
                  lifespan=lifespan)

    # Browser hardening on every response, and a same-origin check on every write
    @app.middleware('http')
    async def security(request: Request, call_next):
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            allowed = set(settings.cors_origin_list) | {f'{request.url.scheme}://{request.url.netloc}'}
            if origin and origin not in allowed:
                return JSONResponse({'message': 'Request from another site was refused.', 'code': 'BAD_ORIGIN',
                                     'detail': 'Request from another site was refused.'}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'same-origin')
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        response.headers.setdefault('Cache-Control', 'no-store')
        if settings.cookie_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        return response

    # Casework or campaign: which database user the request's queries run as (purpose wall)
    app.add_middleware(PurposeMiddleware)
    # Which office the request is for (from its web address); outside the security headers, inside CORS
    app.add_middleware(TenantMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=['*'],
        allow_headers=['*'],
    )

    # Same /api prefix the frontend's apiClient and Vite proxy use. Everything except
    # health and sign-in needs a signed-in user; routes add their own permission checks.
    signed_in = [Depends(current_user)]
    app.include_router(health.router, prefix='/api')
    # /api/public/profile needs no sign-in (the sign-in page shows it); /api/reference checks it itself
    app.include_router(reference.router, prefix='/api')
    app.include_router(auth.router, prefix='/api')
    app.include_router(chat.router, prefix='/api', dependencies=signed_in)
    app.include_router(ai.router, prefix='/api', dependencies=signed_in)
    app.include_router(constituency.router, prefix='/api', dependencies=signed_in)
    app.include_router(dashboard.router, prefix='/api', dependencies=signed_in)
    app.include_router(masters.router, prefix='/api', dependencies=signed_in)
    app.include_router(complaints.router, prefix='/api', dependencies=signed_in)
    app.include_router(imports.router, prefix='/api', dependencies=signed_in)
    app.include_router(alerts.router, prefix='/api', dependencies=signed_in)
    app.include_router(audit.router, prefix='/api', dependencies=signed_in)
    app.include_router(privacy.router, prefix='/api', dependencies=signed_in)
    app.include_router(work_done.router, prefix='/api', dependencies=signed_in)
    app.include_router(super_data.router, prefix='/api', dependencies=signed_in)
    app.include_router(reports.router, prefix='/api', dependencies=signed_in)
    app.include_router(events.router, prefix='/api', dependencies=signed_in)
    app.include_router(notifications.router, prefix='/api', dependencies=signed_in)
    app.include_router(documents.router, prefix='/api', dependencies=signed_in)
    app.include_router(voter_roll.router, prefix='/api', dependencies=signed_in)
    app.include_router(families.router, prefix='/api', dependencies=signed_in)
    app.include_router(expenses.router, prefix='/api', dependencies=signed_in)

    # The frontend's apiClient reads {message, code}; the chat client reads {detail}
    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        code = ERROR_CODES.get(error.status_code, 'HTTP_ERROR')
        body = {'message': str(error.detail), 'code': code, 'detail': error.detail}
        return JSONResponse(body, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(ApiProblem)
    async def api_problem(_: Request, error: ApiProblem) -> JSONResponse:
        body = {'message': error.message, 'code': error.code, 'detail': error.message, 'details': error.details}
        return JSONResponse(body, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        problems = [
            {'field': '.'.join(str(p) for p in e['loc'] if p != 'body'), 'message': e['msg']} for e in error.errors()
        ]
        first = problems[0] if problems else {'field': '', 'message': 'Invalid request'}
        message = f"{first['field']}: {first['message']}" if first['field'] else first['message']
        body = {'message': message, 'code': 'VALIDATION', 'detail': message, 'details': problems}
        return JSONResponse(body, status_code=422)

    # Anything unexpected: log it, and answer with a readable 500 instead of dropping the connection
    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> JSONResponse:
        logging.getLogger('politex').exception('Unhandled error', exc_info=error)
        message = 'Something went wrong on the server. The error has been logged.'
        return JSONResponse({'message': message, 'code': 'SERVER_ERROR', 'detail': message}, status_code=500)

    @app.exception_handler(UnknownTenant)
    async def unknown_tenant(_: Request, error: UnknownTenant) -> JSONResponse:
        message = 'No office is set up at this address.'
        return JSONResponse({'message': message, 'code': 'UNKNOWN_OFFICE', 'detail': message}, status_code=404)

    @app.exception_handler(DatabaseUnavailable)
    async def db_error(_: Request, error: DatabaseUnavailable) -> JSONResponse:
        logging.getLogger('politex.db').error('Database unavailable: %s', error)
        message = 'Cannot reach the database. Check that SQL Server is running and the DB_* settings in .env.'
        return JSONResponse({'message': message, 'code': 'DB_UNAVAILABLE', 'detail': message}, status_code=503)

    return app


app = create_app()
