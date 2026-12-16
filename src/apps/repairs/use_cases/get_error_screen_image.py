"""Скриншот нарушения ТБ: сервер забирает файл из CM и отдаёт его сам.

Фронт не может открыть ссылку на медиасервер CM напрямую: порт принимает только
https с внутренним сертификатом, а ссылка в аналитике строится с http. Файл
отдаём через наш API — на том же адресе, что и остальные данные.
"""

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy.exc import SQLAlchemyError
from starlette import status

from core import get_logger
from shared.errors import HttpError
from shared.integrations.cm.repositories.brigade_error_screens import (
    CMBrigadeErrorScreenRepository,
)

logger = get_logger(__name__)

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
        row = await self._find_screen(screen_id)
        url = (
            build_fetch_url(self._media_base_url, row.screen)
            if row and row.screen
            else None
        )
        if url is None:
            logger.warning(
                "Error screen %s: not found or bad path (row=%s).",
                screen_id,
                "none" if row is None else repr(row.screen),
            )
            raise ErrorScreenNotFoundError

        content, content_type = await self._download(screen_id, url)

        # Не картинку (страница ошибки или входа nginx) и пустой ответ не отдаём:
        # роут кэширует успешный ответ на сутки, битый файл остался бы у пользователя.
        if not content:
            raise self._unavailable(screen_id, url, {"reason": "empty_body"})
        if content_type and not content_type.startswith("image/"):
            raise self._unavailable(
                screen_id,
                url,
                {"reason": "not_an_image", "content_type": content_type},
            )
        return ErrorScreenImage(
            content=content,
            media_type=content_type or DEFAULT_MEDIA_TYPE,
        )

    async def _find_screen(self, screen_id: int) -> Any:  # noqa: ANN401
        try:
            return await self._screens.get_by_id(screen_id)
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "Error screen %s: CM database unavailable: %r",
                screen_id,
                exc,
            )
            raise ErrorScreenUnavailableError(
                details={"reason": "cm_database_unavailable"},
            ) from exc

    async def _download(self, screen_id: int, url: str) -> tuple[bytes, str | None]:
        """Тело читаем потоком и обрываем на лимите: большой файл не копим в памяти."""
        try:
            async with self._http.stream("GET", url) as response:
                if response.status_code == status.HTTP_404_NOT_FOUND:
                    logger.warning(
                        "Error screen %s: file not found at %s.",
                        screen_id,
                        url,
                    )
                    raise ErrorScreenNotFoundError
                if response.status_code != status.HTTP_200_OK:
                    raise self._unavailable(
                        screen_id,
                        url,
                        {"upstream_status": response.status_code},
                    )
                if _declared_size(response) > MAX_IMAGE_BYTES:
                    raise self._unavailable(
                        screen_id,
                        url,
                        {"reason": "file_too_large"},
                    )

                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_IMAGE_BYTES:
                        raise self._unavailable(
                            screen_id,
                            url,
                            {"reason": "file_too_large"},
                        )
                    chunks.append(chunk)
                return b"".join(chunks), response.headers.get("content-type")
        except httpx.HTTPError as exc:
            # у части исключений httpx (ReadTimeout) str(exc) пустой — добавляем тип
            reason = f"{type(exc).__name__}: {exc}"
            raise self._unavailable(screen_id, url, {"reason": reason}) from exc

    @staticmethod
    def _unavailable(
        screen_id: int,
        url: str,
        details: dict[str, Any],
    ) -> ErrorScreenUnavailableError:
        logger.warning(
            "Error screen %s: media server unavailable (%s): %s",
            screen_id,
            url,
            details,
        )
        return ErrorScreenUnavailableError(details=details)


def _declared_size(response: httpx.Response) -> int:
    """Content-Length ответа; 0, если его нет или он не число."""
    try:
        return int(response.headers.get("content-length", 0))
    except ValueError:
        return 0
