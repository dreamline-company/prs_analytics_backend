"""Скриншот нарушения ТБ: сервер забирает файл из CM и отдаёт его сам.

Фронт не может открыть ссылку на медиасервер CM напрямую: порт принимает только
https с внутренним сертификатом, а ссылка в аналитике строится с http. Файл
отдаём через наш API — на том же адресе, что и остальные данные.
"""

from dataclasses import dataclass
from urllib.parse import quote

import httpx
from starlette import status

from shared.errors import HttpError
from shared.integrations.cm.repositories.brigade_error_screens import (
    CMBrigadeErrorScreenRepository,
)

MAX_IMAGE_BYTES = 20 * 1024 * 1024
DEFAULT_MEDIA_TYPE = "image/png"


class ErrorScreenNotFoundError(HttpError):
    message = "Error screen image not found."
    code = "error_screen_not_found"
    status_code = status.HTTP_404_NOT_FOUND


class ErrorScreenUnavailableError(HttpError):
    message = "Error screen image is unavailable."
    code = "error_screen_unavailable"
    status_code = status.HTTP_502_BAD_GATEWAY


@dataclass(slots=True, frozen=True)
class ErrorScreenImage:
    content: bytes
    media_type: str


def build_fetch_url(media_base_url: str, screen: str) -> str | None:
    """Адрес файла на медиасервере; None, если путь подозрительный.

    Путь приходит из базы CM, но наружу мы его проксируем — поэтому не даём
    выйти за каталог медиа (``..``) или подменить адрес (``//``, схема).
    """
    path = screen.strip().lstrip("/")
    parts = path.split("/")
    if (
        not path
        or "\\" in path
        or ":" in parts[0]
        or any(part in {"", ".", ".."} for part in parts)
    ):
        return None
    return f"{media_base_url.rstrip('/')}/{quote(path, safe='/')}"


class GetErrorScreenImageUseCase:
    def __init__(
        self,
        *,
        cm_brigade_error_screen_repository: CMBrigadeErrorScreenRepository,
        http_client: httpx.AsyncClient,
        media_base_url: str,
    ) -> None:
        self._screens = cm_brigade_error_screen_repository
        self._http = http_client
        self._media_base_url = media_base_url

    async def execute(self, screen_id: int) -> ErrorScreenImage:
        row = await self._screens.get_by_id(screen_id)
        url = (
            build_fetch_url(self._media_base_url, row.screen)
            if row and row.screen
            else None
        )
        if url is None:
            raise ErrorScreenNotFoundError

        try:
            response = await self._http.get(url)
        except httpx.HTTPError as exc:
            raise ErrorScreenUnavailableError(details={"reason": str(exc)}) from exc

        if response.status_code == status.HTTP_404_NOT_FOUND:
            raise ErrorScreenNotFoundError
        if response.status_code != status.HTTP_200_OK:
            raise ErrorScreenUnavailableError(
                details={"upstream_status": response.status_code},
            )
        if len(response.content) > MAX_IMAGE_BYTES:
            raise ErrorScreenUnavailableError(details={"reason": "file too large"})

        media_type = response.headers.get("content-type", DEFAULT_MEDIA_TYPE)
        if not media_type.startswith("image/"):
            media_type = DEFAULT_MEDIA_TYPE
        return ErrorScreenImage(content=response.content, media_type=media_type)
