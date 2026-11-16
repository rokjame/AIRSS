import asyncio
import os
from pathlib import Path

import httpx
import pytest

from airss.config import Config
from airss.main import assert_single_worker, create_app


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(data_dir=tmp_path / "data")


async def test_healthz_reports_schema_version(config: Config):
    app = create_app(config)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        async with _lifespan(app):
            response = await client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["schema_version"] >= 1
    assert body["instance"] == "AIRSS"


async def test_startup_creates_data_directory(config: Config):
    app = create_app(config)
    async with _lifespan(app):
        assert config.data_dir.is_dir()
        assert config.db_path.is_file()


async def test_shutdown_leaves_no_wal_file(config: Config):
    """关闭时 checkpoint(TRUNCATE) 应把 -wal 合并回主库。"""
    app = create_app(config)
    async with _lifespan(app):
        db = app.state.db
        await db.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES ('k', 'v', 't')"
        )
        wal = config.db_path.with_name(config.db_path.name + "-wal")
        assert wal.exists()

    assert not wal.exists() or wal.stat().st_size == 0


def test_multi_worker_is_refused(monkeypatch):
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    with pytest.raises(SystemExit, match="只支持单进程"):
        assert_single_worker()


def test_single_worker_is_allowed(monkeypatch):
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    assert_single_worker()
    monkeypatch.delenv("WEB_CONCURRENCY")
    assert_single_worker()


class _lifespan:
    """在 ASGITransport 之外手动驱动 lifespan，避免依赖 client 的 close 顺序。"""

    def __init__(self, app):
        self.app = app
        self._ctx = None

    async def __aenter__(self):
        self._ctx = self.app.router.lifespan_context(self.app)
        await self._ctx.__aenter__()
        return self.app

    async def __aexit__(self, *exc_info):
        await self._ctx.__aexit__(*exc_info)
