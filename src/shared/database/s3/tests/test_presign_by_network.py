"""Ссылка на файл — под адрес того, кто спрашивает: из сети промысла внутренняя."""

import asyncio
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from shared.database.s3.storage import AiobotoFileStorage
from shared.dependencies import db
from shared.dependencies.db import RequestPresignClientFactory

PUBLIC = "http://188.127.32.82:8432"
INTERNAL = "http://10.32.10.90:8432"

# API через nginx на .99: он передаёт Host без порта.
API_INTERNAL = "10.32.10.99"
API_PUBLIC = "188.127.32.80"


@pytest.fixture(autouse=True)
def _addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db.settings, "S3_PUBLIC_URL", PUBLIC)
    monkeypatch.setattr(db.settings, "S3_INTERNAL_PUBLIC_URL", INTERNAL)
    monkeypatch.setattr(db.settings, "S3_INTERNAL_HOST_PREFIX", "10.32.10.")


def _request(*, host: str, origin: str | None = None) -> Request:
    headers = [(b"host", host.encode())]
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "headers": headers})


def _link(request: Request) -> str:
    storage = AiobotoFileStorage(
        bucket_name="bucket",
        client_factory=db.get_aioboto_client_factory(),
        presign_client_factory=db.get_request_presign_client_factory(request),
    )
    url = asyncio.run(storage.generate_presigned_url("a/b.png", expires_in=60))
    parts = urlsplit(url)
    assert "X-Amz-Signature" in parts.query
    return f"{parts.scheme}://{parts.netloc}"


@pytest.mark.parametrize(
    ("host", "origin"),
    [
        (API_INTERNAL, "http://10.32.10.100:8083"),
        (API_INTERNAL, None),
        # Последнее число любое, и у фронта, и у API.
        ("10.32.10.7:8445", "http://10.32.10.231:8081"),
        # Страница открыта изнутри, а API зашит внешний.
        (API_PUBLIC, "http://10.32.10.100:8081"),
    ],
)
def test_internal_address_gets_internal_link(host: str, origin: str | None) -> None:
    assert _link(_request(host=host, origin=origin)) == INTERNAL


@pytest.mark.parametrize(
    ("host", "origin"),
    [
        (API_PUBLIC, "http://localhost:3017"),
        (API_PUBLIC, "http://188.94.158.95:8002"),
        (API_PUBLIC, None),
        # Похожие адреса — не наша сеть.
        ("10.32.100.5", None),
        ("110.32.10.5", None),
        (API_PUBLIC, "http://example.com/?from=10.32.10.1"),
        (API_PUBLIC, "http://[битый"),
    ],
)
def test_other_addresses_get_public_link(host: str, origin: str | None) -> None:
    assert _link(_request(host=host, origin=origin)) == PUBLIC


def test_without_internal_address_everyone_gets_public_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db.settings, "S3_INTERNAL_PUBLIC_URL", None)

    assert _link(_request(host=API_INTERNAL)) == PUBLIC


def test_empty_prefix_does_not_make_everyone_internal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db.settings, "S3_INTERNAL_HOST_PREFIX", "")

    assert _link(_request(host=API_PUBLIC)) == PUBLIC


def test_dependency_resolves_from_request_headers() -> None:
    app = FastAPI()

    @app.get("/link")
    async def link(factory: RequestPresignClientFactory) -> str:
        async with factory() as client:
            return str(client.meta.endpoint_url)  # type: ignore[attr-defined]

    with TestClient(app) as client:
        inside = client.get("/link", headers={"host": API_INTERNAL})
        outside = client.get("/link", headers={"host": API_PUBLIC})

    assert (inside.json(), outside.json()) == (INTERNAL, PUBLIC)
