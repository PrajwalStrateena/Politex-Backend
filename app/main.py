"""POLITEX backend. Run: uvicorn app.main:app --reload --port 8080"""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import chat, health
from app.core.config import get_settings

logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title='POLITEX API', version='0.1.0', docs_url='/api/docs', openapi_url='/api/openapi.json')

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=['*'],
        allow_headers=['*'],
    )

    # Same /api prefix the frontend's apiClient and Vite proxy use
    app.include_router(health.router, prefix='/api')
    app.include_router(chat.router, prefix='/api')
    return app


app = create_app()
