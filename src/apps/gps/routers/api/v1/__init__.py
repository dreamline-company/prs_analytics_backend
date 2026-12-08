from fastapi import APIRouter

from .gps import router as gps_router

router = APIRouter(prefix="/v1")
router.include_router(gps_router)
