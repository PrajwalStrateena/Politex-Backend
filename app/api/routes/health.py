from fastapi import APIRouter

from app.core.config import get_settings

router = APIRouter(tags=['health'])


@router.get('/health')
def health() -> dict:
    settings = get_settings()
    return {'status': 'ok', 'llm_providers': [p.name for p in settings.providers]}
