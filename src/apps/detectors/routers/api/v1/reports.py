from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from apps.detectors.dto.internal.daily_sheet import DailySheetDTO
from apps.detectors.dto.internal.r2_loss_report import R2LossReportDTO
from apps.detectors.dto.internal.tech_signals_report import TechSignalsReportDTO
from apps.detectors.dto.queries.daily_sheet import GetDailySheetQuery, SheetDetectorCode
from apps.detectors.dto.responses.daily_sheet import DailySheetResponseDTO
from apps.detectors.dto.responses.r2_loss_report import R2LossReportResponseDTO
from apps.detectors.dto.responses.tech_signals_report import (
    TechSignalsReportResponseDTO,
)
from apps.detectors.use_cases.get_daily_sheet import GetDailySheetUseCase
from apps.detectors.use_cases.get_r2_loss_report import GetR2LossReportUseCase
from apps.detectors.use_cases.get_tech_signals_report import (
    GetTechSignalsReportUseCase,
)
from core.settings import get_settings
from shared.database.s3.storage import AiobotoFileStorage
from shared.dependencies.db import (
    RequestPresignClientFactory,
    get_aioboto_client_factory,
    get_app_session,
)
from shared.dto.api import AppResponse

router = APIRouter(prefix="/reports", tags=["detectors"])
settings = get_settings()


@router.get(
    "/daily-sheet",
    response_model=AppResponse[DailySheetDTO],
    summary="Суточная ведомость отклонений по правилу R2 / R9 на НГДУ",
    description=(
        "Ведомость за дату — сохранённый артефакт: первый запрос собирает её "
        "из записанных эпизодов (правило не перезапускается) и кладёт docx в S3, "
        "повторные отдают готовое. 409 — за дату нет телеметрии СДМО по НГДУ, "
        "ведомость не собирается, чтобы пустая таблица не читалась как "
        "«отклонений нет»."
    ),
)
async def get_daily_sheet(  # noqa: PLR0913
    session: Annotated[AsyncSession, Depends(get_app_session)],
    presign_client_factory: RequestPresignClientFactory,
    detector_code: Annotated[SheetDetectorCode, Query(description="R2 | R9")],
    ngdu_id: Annotated[
        int,
        Query(ge=1, description="НГДУ — org.id из /org/v1/ngdus"),
    ],
    sheet_date: Annotated[
        date,
        Query(alias="date", description="Дата ведомости, YYYY-MM-DD"),
    ],
    oil_field_names: Annotated[
        list[str] | None,
        Query(
            alias="oil_field_name",
            description=(
                "Месторождение по имени или префиксу из /org/v1/oil-fields "
                "(без учёта регистра); параметр повторяемый — "
                "?oil_field_name=BLG&oil_field_name=GRN. Без него — весь НГДУ"
            ),
        ),
    ] = None,
    rebuild: Annotated[  # noqa: FBT002 — query-параметр FastAPI
        bool,
        Query(description="Пересобрать, даже если ведомость за дату уже есть"),
    ] = False,
    expires_in: Annotated[
        int,
        Query(ge=60, le=7 * 24 * 3600, description="Срок ссылки на файл, сек"),
    ] = 3600,
) -> DailySheetResponseDTO:
    storage = AiobotoFileStorage(
        bucket_name=settings.S3_BUCKET_NAME,
        client_factory=get_aioboto_client_factory(),
        presign_client_factory=presign_client_factory,
    )
    sheet = await GetDailySheetUseCase(session, storage=storage).execute(
        GetDailySheetQuery(
            detector_code=detector_code,
            ngdu_id=ngdu_id,
            sheet_date=sheet_date,
            oil_field_names=oil_field_names,
            rebuild=rebuild,
            expires_in=expires_in,
        ),
    )
    return DailySheetResponseDTO(data=sheet)


@router.get(
    "/r2-losses",
    response_model=AppResponse[R2LossReportDTO],
    summary="Отчёт «Обрыв штанг»: скважины с сигналом R2 без ремонта и недобор нефти",
    description=(
        "Один отчёт на дату по всем НГДУ — сохранённый артефакт: первый запрос "
        "собирает его из записанных эпизодов R2 и кладёт xlsx в S3, повторные "
        "отдают готовое (отчёт, собранный до 07:00 следующего дня, при "
        "следующем запросе пересобирается). В отчёт попадают скважины с "
        "эпизодом R2 за 60 суток, не признанным проверкой ложным, без начатого "
        "ремонта, которые после сигнала так и не заработали с нормальным "
        "моментом. 409 — за дату нет телеметрии ни одной станции R2."
    ),
)
async def get_r2_loss_report(
    session: Annotated[AsyncSession, Depends(get_app_session)],
    presign_client_factory: RequestPresignClientFactory,
    report_date: Annotated[
        date,
        Query(alias="date", description="Дата отчёта, YYYY-MM-DD"),
    ],
    rebuild: Annotated[  # noqa: FBT002 — query-параметр FastAPI
        bool,
        Query(description="Пересобрать, даже если отчёт за дату уже есть"),
    ] = False,
    expires_in: Annotated[
        int,
        Query(ge=60, le=7 * 24 * 3600, description="Срок ссылки на файл, сек"),
    ] = 3600,
) -> R2LossReportResponseDTO:
    storage = AiobotoFileStorage(
        bucket_name=settings.S3_BUCKET_NAME,
        client_factory=get_aioboto_client_factory(),
        presign_client_factory=presign_client_factory,
    )
    report = await GetR2LossReportUseCase(session, storage=storage).execute(
        report_date,
        rebuild=rebuild,
        expires_in=expires_in,
    )
    return R2LossReportResponseDTO(data=report)


@router.get(
    "/tech-signals",
    response_model=AppResponse[list[TechSignalsReportDTO]],
    summary="Сигналы для технолога: скважины с сигналом R2/R9 без ремонта по НГДУ",
    description=(
        "Отчёт на дату — свой xlsx на каждый подключённый НГДУ, сохранённый "
        "артефакт: первый запрос собирает отчёты всех НГДУ и кладёт файлы в S3, "
        "повторные отдают готовое (собранный до 07:00 следующего дня при "
        "следующем запросе пересобирается). ЭВН (R2) — скважины отчёта «Обрыв "
        "штанг»: сигнал без ремонта, на конец дня не добывают. ШГН (R9) — "
        "последнее событие скважины, подтверждённое или ожидающее проверки, без "
        "ремонта. 409 — за дату нет телеметрии ни одной станции R2."
    ),
)
async def get_tech_signals_report(
    session: Annotated[AsyncSession, Depends(get_app_session)],
    report_date: Annotated[
        date,
        Query(alias="date", description="Дата отчёта, YYYY-MM-DD"),
    ],
    ngdu_id: Annotated[
        int | None,
        Query(ge=1, description="НГДУ — org.id из /org/v1/ngdu; без него — все"),
    ] = None,
    rebuild: Annotated[  # noqa: FBT002 — query-параметр FastAPI
        bool,
        Query(description="Пересобрать, даже если отчёт за дату уже есть"),
    ] = False,
    expires_in: Annotated[
        int,
        Query(ge=60, le=7 * 24 * 3600, description="Срок ссылки на файл, сек"),
    ] = 3600,
) -> TechSignalsReportResponseDTO:
    storage = AiobotoFileStorage(
        bucket_name=settings.S3_BUCKET_NAME,
        client_factory=get_aioboto_client_factory(),
        presign_client_factory=get_aioboto_presign_client_factory(),
    )
    reports = await GetTechSignalsReportUseCase(session, storage=storage).execute(
        report_date,
        ngdu_id=ngdu_id,
        rebuild=rebuild,
        expires_in=expires_in,
    )
    return TechSignalsReportResponseDTO(data=reports)
