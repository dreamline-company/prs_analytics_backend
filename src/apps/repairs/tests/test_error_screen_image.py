"""Скриншот нарушения: проксируем файл из CM и не даём выйти за каталог медиа."""

import asyncio
from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from apps.repairs.use_cases import get_error_screen_image as use_case_module
from apps.repairs.use_cases.get_error_screen_image import (
    ErrorScreenNotFoundError,
    ErrorScreenUnavailableError,
    GetErrorScreenImageUseCase,
    build_fetch_url,
)

BASE = "https://cm.example:8000/media"


class _Screens:
    def __init__(
        self,
        screen: str | None,
        error: Exception | None = None,
    ) -> None:
        self._row = None if screen is None else SimpleNamespace(screen=screen)
        self._error = error

    async def get_by_id(self, _screen_id: int) -> SimpleNamespace | None:
        if self._error is not None:
            raise self._error
        return self._row


def _run(
    screen: str | None,
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    db_error: Exception | None = None,
) -> object:
    async def go() -> object:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GetErrorScreenImageUseCase(
                cm_brigade_error_screen_repository=_Screens(screen, db_error),  # type: ignore[arg-type]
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


def _details(exc: pytest.ExceptionInfo[ErrorScreenUnavailableError]) -> dict:
    return exc.value.details


def test_html_with_200_is_502_not_an_image() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<html>login</html>",
            headers={"content-type": "text/html"},
        )

    with pytest.raises(ErrorScreenUnavailableError) as exc:
        _run("screens/x.png", handler)

    assert _details(exc) == {"reason": "not_an_image", "content_type": "text/html"}


def test_empty_body_is_502() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"", headers={"content-type": "image/png"})

    with pytest.raises(ErrorScreenUnavailableError) as exc:
        _run("screens/x.png", handler)

    assert _details(exc) == {"reason": "empty_body"}


def test_missing_content_type_falls_back_to_png() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"\x89PNG")

    image = _run("screens/x.png", handler)

    assert image.media_type == "image/png"  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "db_error",
    [
        ConnectionRefusedError("refused"),
        TimeoutError(),
        OperationalError("select", {}, Exception("pool exhausted")),
    ],
)
def test_cm_database_down_is_502(db_error: Exception) -> None:
    with pytest.raises(ErrorScreenUnavailableError) as exc:
        _run("screens/x.png", lambda _r: httpx.Response(200), db_error=db_error)

    assert _details(exc) == {"reason": "cm_database_unavailable"}


def test_empty_httpx_error_message_still_names_the_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        empty = ""
        raise httpx.ReadTimeout(empty)

    with pytest.raises(ErrorScreenUnavailableError) as exc:
        _run("screens/x.png", handler)

    assert _details(exc)["reason"].startswith("ReadTimeout")


def test_declared_size_over_limit_is_502_without_reading_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(use_case_module, "MAX_IMAGE_BYTES", 10)
    read: list[bytes] = []

    async def body():  # noqa: ANN202
        read.append(b"x")
        yield b"x" * 100

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=body(),
            headers={"content-type": "image/png", "content-length": "100"},
        )

    with pytest.raises(ErrorScreenUnavailableError) as exc:
        _run("screens/x.png", handler)

    assert _details(exc) == {"reason": "file_too_large"}
    assert read == []  # тело даже не начали читать


def test_stream_without_length_is_cut_at_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(use_case_module, "MAX_IMAGE_BYTES", 10)
    chunks_read: list[int] = []

    async def body():  # noqa: ANN202
        for i in range(100):
            chunks_read.append(i)
            yield b"x" * 8

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=body(),
            headers={"content-type": "image/png"},
        )

    with pytest.raises(ErrorScreenUnavailableError) as exc:
        _run("screens/x.png", handler)

    assert _details(exc) == {"reason": "file_too_large"}
    assert len(chunks_read) < 5  # оборвали на втором куске, а не дочитали все 100


@pytest.mark.parametrize(
    ("screen", "handler", "db_error"),
    [
        (None, lambda _r: httpx.Response(200), None),
        ("screens/x.png", lambda _r: httpx.Response(404), None),
        ("screens/x.png", lambda _r: httpx.Response(503), None),
        ("screens/x.png", lambda _r: httpx.Response(200, content=b""), None),
        ("screens/x.png", lambda _r: httpx.Response(200), ConnectionRefusedError()),
    ],
)
def test_every_failure_is_logged_with_screen_id(
    monkeypatch: pytest.MonkeyPatch,
    screen: str | None,
    handler: Callable[[httpx.Request], httpx.Response],
    db_error: Exception | None,
) -> None:
    warnings: list[tuple] = []
    monkeypatch.setattr(
        use_case_module.logger,
        "warning",
        lambda *args, **_kw: warnings.append(args),
    )

    with pytest.raises((ErrorScreenNotFoundError, ErrorScreenUnavailableError)):
        _run(screen, handler, db_error=db_error)

    assert len(warnings) == 1
    assert 1 in warnings[0]  # screen_id попадает в сообщение
