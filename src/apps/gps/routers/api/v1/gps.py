from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from apps.gps.dto.responses.lift_location import (
    LiftLocationDTO,
    LiftLocationsResponseDTO,
)
from apps.gps.repositories.gps import GpsMessageRepository, GpsUnitRepository
from apps.gps.use_cases.list_lift_locations import ListLiftLocationsUseCase
from apps.org.repositories.oil_field import OilFieldRepository
from apps.org.repositories.org import OrgRepository
from apps.repairs.repositories.repair import RepairRepository
from apps.repairs.repositories.reports import RepairSummaryRepository
from apps.wells.repositories.coords import WellCoordRepository
from apps.wells.repositories.well import WellRepository
from apps.wells.repositories.well_org import WellOrgRepository
from apps.wells.services import NGDUWellsService
from shared.dependencies.db import get_app_session
from shared.dto.api import AppResponse

router = APIRouter(prefix="/lifts", tags=["gps"])


@router.get("/locations", response_model=AppResponse[list[LiftLocationDTO]])
async def list_lift_locations(
    app_session: Annotated[AsyncSession, Depends(get_app_session)],
    ngdu_id: Annotated[
        int,
        Query(ge=1, description="Local Org.id of the NGDU"),
    ],
) -> LiftLocationsResponseDTO:
    """Подъёмники бригад НГДУ: последняя GPS-точка и ближайшая скважина."""
    use_case = ListLiftLocationsUseCase(
        ngdu_wells_service=NGDUWellsService(
            org_repository=OrgRepository(session=app_session),
            well_repository=WellRepository(session=app_session),
            well_org_repository=WellOrgRepository(session=app_session),
            oil_field_repository=OilFieldRepository(session=app_session),
        ),
        well_coord_repository=WellCoordRepository(session=app_session),
        summary_repository=RepairSummaryRepository(session=app_session),
        repair_repository=RepairRepository(session=app_session),
        gps_unit_repository=GpsUnitRepository(session=app_session),
        gps_message_repository=GpsMessageRepository(session=app_session),
    )
    return AppResponse(data=await use_case.execute(ngdu_id))
