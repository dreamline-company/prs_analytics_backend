"""Скриншот нарушения: проксируем файл из CM и не даём выйти за каталог медиа."""

import asyncio
from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest

from apps.repairs.use_cases.get_error_screen_image import (
    ErrorScreenNotFoundError,
    ErrorScreenUnavailableError,
    GetErrorScreenImageUseCase,
    build_fetch_url,
)

BASE = "https://cm.example:8000/media"


class _Screens:
    def __init__(self, screen: str | None) -> None:
        self._row = None if screen is None else SimpleNamespace(screen=screen)

    async def get_by_id(self, _screen_id: int) -> SimpleNamespace | None:
        return self._row


def _run(
    screen: str | None,
    handler: Callable[[httpx.Request], httpx.Response],
) -> object:
    async def go() -> object:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GetErrorScreenImageUseCase(
                cm_brigade_error_screen_repository=_Screens(screen),  # type: ignore[arg-type]
                http_client=client,
                media_base_url=BASE,
            ).execute(1)

    return asyncio.run(go())


def test_build_fetch_url_joins_and_quotes() -> None:
    assert (
        build_fetch_url(BASE + "/", "/screens/a b.png") == f"{BASE}/screens/a%20b.png"
    )


@pytest.mark.parametrize(
    "screen",
    ["", "../etc/passwd", "screens/../x.png", "http://evil.com/x.png", "a\\b.png"],
)
def test_build_fetch_url_rejects_suspicious_paths(screen: str) -> None:
    assert build_fetch_url(BASE, screen) is None


def test_leading_slashes_cannot_change_host() -> None:
    # «//evil.com/x.png» не становится адресом другого хоста: слеши срезаются,
    # путь остаётся внутри каталога медиа
    assert build_fetch_url(BASE, "//evil.com/x.png") == f"{BASE}/evil.com/x.png"


def test_returns_file_from_media_server() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200,
            content=b"PNG",
            headers={"content-type": "image/png"},
        )

    image = _run("screens/x.png", handler)

    assert seen == [f"{BASE}/screens/x.png"]
    assert image.content == b"PNG"  # type: ignore[attr-defined]
    assert image.media_type == "image/png"  # type: ignore[attr-defined]


def test_non_image_content_type_is_replaced() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x", headers={"content-type": "text/html"})

    assert _run("screens/x.png", handler).media_type == "image/png"  # type: ignore[attr-defined]


def test_unknown_screen_is_404() -> None:
    with pytest.raises(ErrorScreenNotFoundError):
        _run(None, lambda _r: httpx.Response(200))


def test_missing_file_is_404() -> None:
    with pytest.raises(ErrorScreenNotFoundError):
        _run("screens/x.png", lambda _r: httpx.Response(404))


def test_upstream_error_is_502() -> None:
    with pytest.raises(ErrorScreenUnavailableError):
        _run("screens/x.png", lambda _r: httpx.Response(500))


def test_unreachable_media_server_is_502() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        msg = "boom"
        raise httpx.ConnectError(msg)

    with pytest.raises(ErrorScreenUnavailableError):
        _run("screens/x.png", handler)
