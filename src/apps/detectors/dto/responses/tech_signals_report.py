from apps.detectors.dto.internal.tech_signals_report import TechSignalsReportDTO
from shared.dto.api import AppResponse


class TechSignalsReportResponseDTO(AppResponse[list[TechSignalsReportDTO]]): ...
