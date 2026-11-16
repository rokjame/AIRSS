"""统一设置注册表与端点。

覆盖三件事：注册表本身的读写与校验、布尔值两种历史写法都能读、
未知 key 与只读项必须被拒。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.config import Config
from airss.main import create_app
from airss.store import Database, migrate
from airss.store import settings_schema
from airss.store.clock import to_iso
from datetime import datetime, timezone

STRONG = "a-long-enough-password"
ISO = to_iso(datetime(2026, 1, 1, tzinfo=timezone.utc))


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "t.db")
    database.connect()
    migrate(database.write_conn)
    try:
        yield database
    finally:
        database.close()


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    config = Config(
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "no-static",
        cookie_secure=False,
    )
    app = create_app(config)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def register(client: httpx.AsyncClient, email: str) -> None:
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 201, response.text


# ---- 注册表 ----

def test_every_spec_has_unique_key():
    keys = [item.key for item in settings_schema.SETTINGS]
    assert len(keys) == len(set(keys))


def test_spec_lookup_rejects_unknown_key():
    with pytest.raises(settings_schema.SettingError):
        settings_schema.spec("no.such.key")


async def test_read_returns_defaults_on_empty_db(db: Database):
    values = await settings_schema.read(db)
    assert values[settings_schema.CLEANUP_ENABLED.key] is False
    assert values[settings_schema.CLEANUP_CONTENT_DAYS.key] == 30
    assert values[settings_schema.EVENT_SIMILARITY_THRESHOLD.key] == pytest.approx(0.80)
    assert values[settings_schema.REGISTRATION_OPEN.key] is True


async def test_read_accepts_both_bool_spellings(db: Database):
    """老库里 "1"/"0" 和 "true"/"false" 混着写，两种都要能读。"""
    await db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, '1', ?)",
        (settings_schema.CLEANUP_ENABLED.key, ISO),
    )
    assert await settings_schema.read_one(db, settings_schema.CLEANUP_ENABLED.key) is True

    await db.execute(
        "UPDATE settings SET value = 'false' WHERE key = ?",
        (settings_schema.CLEANUP_ENABLED.key,),
    )
    assert await settings_schema.read_one(db, settings_schema.CLEANUP_ENABLED.key) is False


async def test_read_falls_back_on_garbage(db: Database):
    """一条脏数据不该让设置页打不开。"""
    await db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, 'not-a-number', ?)",
        (settings_schema.CLEANUP_CONTENT_DAYS.key, ISO),
    )
    assert (
        await settings_schema.read_one(db, settings_schema.CLEANUP_CONTENT_DAYS.key)
        == settings_schema.CLEANUP_CONTENT_DAYS.default
    )


async def test_read_clamps_out_of_range(db: Database):
    await db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, '99999', ?)",
        (settings_schema.MEDIA_MAX_SIZE_MB.key, ISO),
    )
    assert (
        await settings_schema.read_one(db, settings_schema.MEDIA_MAX_SIZE_MB.key)
        == settings_schema.MEDIA_MAX_SIZE_MB.maximum
    )


async def test_write_encodes_bool_as_true_false(db: Database):
    await settings_schema.write(
        db, {settings_schema.CLEANUP_ENABLED.key: True}, now_iso=ISO
    )
    row = await db.fetch_one(
        "SELECT value FROM settings WHERE key = ?",
        (settings_schema.CLEANUP_ENABLED.key,),
    )
    assert row is not None and row["value"] == "true"


async def test_write_rejects_unknown_key(db: Database):
    with pytest.raises(settings_schema.SettingError):
        await settings_schema.write(db, {"no.such.key": 1}, now_iso=ISO)


async def test_write_rejects_read_only(db: Database):
    with pytest.raises(settings_schema.SettingError):
        await settings_schema.write(
            db, {settings_schema.AI_CONFIG.key: {"provider": "x"}}, now_iso=ISO
        )


async def test_write_rejects_out_of_range(db: Database):
    with pytest.raises(settings_schema.SettingError):
        await settings_schema.write(
            db, {settings_schema.EVENT_SIMILARITY_THRESHOLD.key: 1.5}, now_iso=ISO
        )


async def test_write_is_atomic_on_validation_failure(db: Database):
    """一批里有一个不合规，就一个都不该写进去。"""
    with pytest.raises(settings_schema.SettingError):
        await settings_schema.write(
            db,
            {
                settings_schema.CLEANUP_ENABLED.key: True,
                settings_schema.CLEANUP_CONTENT_DAYS.key: -5,
            },
            now_iso=ISO,
        )
    row = await db.fetch_one(
        "SELECT value FROM settings WHERE key = ?",
        (settings_schema.CLEANUP_ENABLED.key,),
    )
    assert row is None


async def test_snapshot_hides_read_only_values(db: Database):
    await settings_schema.write(
        db, {settings_schema.CLEANUP_CONTENT_DAYS.key: 14}, now_iso=ISO
    )
    snap = await settings_schema.snapshot(db)
    by_key = {item["key"]: item for item in snap["settings"]}
    assert by_key[settings_schema.CLEANUP_CONTENT_DAYS.key]["value"] == 14
    # ai_config 里可能有加密串，一律不回传
    assert by_key[settings_schema.AI_CONFIG.key]["value"] is None


async def test_snapshot_marks_dedicated_ui(db: Database):
    """有专属界面的项要在元信息里标出来，通用设置表才不会重复渲染。"""
    snap = await settings_schema.snapshot(db)
    by_key = {item["key"]: item for item in snap["settings"]}
    assert by_key[settings_schema.CLEANUP_ENABLED.key]["dedicated_ui"] is True
    assert by_key[settings_schema.AI_CONFIG.key]["dedicated_ui"] is True
    # 事件聚合没有专属界面，由通用设置表渲染
    assert by_key[settings_schema.EVENT_GROUPING_ENABLED.key]["dedicated_ui"] is False


# ---- HTTP ----

async def test_settings_endpoint_requires_admin(client: httpx.AsyncClient):
    await register(client, "root@example.com")
    await register(client, "member@example.com")

    assert (await client.get("/api/settings")).status_code == 403
    assert (
        await client.put("/api/settings", json={"values": {"cleanup.enabled": True}})
    ).status_code == 403


async def test_settings_endpoint_roundtrip(client: httpx.AsyncClient):
    await register(client, "admin@example.com")

    initial = await client.get("/api/settings")
    assert initial.status_code == 200, initial.text
    keys = {item["key"] for item in initial.json()["settings"]}
    assert settings_schema.CLEANUP_ENABLED.key in keys

    saved = await client.put(
        "/api/settings",
        json={"values": {"cleanup.enabled": True, "cleanup.content_retention_days": 14}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["updated"] == {
        "cleanup.enabled": True,
        "cleanup.content_retention_days": 14,
    }

    again = await client.get("/api/settings")
    by_key = {item["key"]: item for item in again.json()["settings"]}
    assert by_key["cleanup.enabled"]["value"] is True
    assert by_key["cleanup.content_retention_days"]["value"] == 14


async def test_settings_endpoint_rejects_unknown_key(client: httpx.AsyncClient):
    await register(client, "admin@example.com")

    response = await client.put("/api/settings", json={"values": {"nope": 1}})
    assert response.status_code == 400
    assert "未知设置项" in response.json()["detail"]


async def test_settings_endpoint_rejects_out_of_range(client: httpx.AsyncClient):
    await register(client, "admin@example.com")

    response = await client.put(
        "/api/settings", json={"values": {"event_similarity_threshold": 2.0}}
    )
    assert response.status_code == 400
