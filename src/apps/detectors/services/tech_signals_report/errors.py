from starlette import status

from shared.errors import HttpError


class TechSignalsReportDateInFutureError(HttpError):
    message = "Report date is in the future."
    code = "tech_signals_report_date_in_future"
    status_code = status.HTTP_400_BAD_REQUEST


class TechSignalsReportDataNotReadyError(HttpError):
    """За дату нет телеметрии ни одной станции R2 — отчёт не собираем, чтобы
    пустой список не читался как «сигналов без ремонта нет»."""

    message = "No SDMO telemetry for R2 stations on this date; report not built."
    code = "tech_signals_report_data_not_ready"
    status_code = status.HTTP_409_CONFLICT


class TechSignalsReportNgduNotFoundError(HttpError):
    message = "NGDU not found."
    code = "tech_signals_report_ngdu_not_found"
    status_code = status.HTTP_404_NOT_FOUND
