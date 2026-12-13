from fastapi import APIRouter
from app.core.config import settings
from app.core.production_safety import is_production_runtime

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def health_check():
    return {
        "status": "healthy",
        "service": "qa-intelligence-hub-api",
        "version": settings.app_version,
        "environment": settings.environment,
        # True on the public Vercel demo, where state-changing requests are blocked.
        "public_demo_read_only": is_production_runtime(),
    }