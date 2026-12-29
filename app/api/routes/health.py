from fastapi import APIRouter

from app.core.config import get_settings
from app.core.tenancy import _current

router = APIRouter(tags=['health'])


@router.get('/health')
def health() -> dict:
    """No sign-in and no office needed (load balancer checks). Names the office only when the address has one."""
    settings = get_settings()
    tenant = _current.get()
    return {'status': 'ok', 'llm_providers': [p.name for p in settings.providers],
            'multiOffice': settings.multi_tenant, 'office': tenant.code if tenant else None}
