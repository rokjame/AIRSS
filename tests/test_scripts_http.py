"""脚本源的 HTTP 层：权限与真实执行。

脚本源是唯一会执行服务器文件的入口，因此"谁能建"必须由服务端把关，
不能只靠前端不显示这个选项。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest_asyncio

from airss.config import Config
from airss.main import create_app

STRONG = "a-long-enough-password"

SCRIPT_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>脚本生成的源</title>
<item><title>甲</title><link>https://example.com/a</link></item>
<item><title>乙</title><link>https://example.com/b</link></item>
</channel></rss>
"""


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


async def register(client: httpx.AsyncClient, email: str) -> int:
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def plant_script(tmp_path: Path, name: str = "feed.py") -> None:
    root = tmp_path / "data" / "scripts"
    root.mkdir(parents=True, exist_ok=True)
    # repr 里的三引号会带上换行，print 出来就是完整的 RSS
    (root / name).write_text(f"print({SCRIPT_RSS!r})", encoding="utf-8")


async def test_member_cannot_create_script_feed(client: httpx.AsyncClient, tmp_path: Path) -> None:
    await register(client, "root@example.com")
    plant_script(tmp_path)
    # 第二个注册者是普通成员
    await register(client, "member@example.com")

    response = await client.post(
        "/api/subscriptions",
        json={
            "url": "https://example.com/script",
            "source_type": "script",
            "source_config": {"script": "feed.py"},
        },
    )

    assert response.status_code == 403
    assert "管理员" in response.json()["detail"]


async def test_admin_can_create_script_feed(client: httpx.AsyncClient, tmp_path: Path) -> None:
    await register(client, "root@example.com")
    plant_script(tmp_path)

    response = await client.post(
        "/api/subscriptions",
        json={
            "url": "https://example.com/script",
            "source_type": "script",
            "source_config": {"script": "feed.py"},
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["feed"]["source_type"] == "script"
    assert body["feed"]["title"] == "脚本生成的源"


async def test_script_path_escape_is_rejected(client: httpx.AsyncClient, tmp_path: Path) -> None:
    """配置里写 ../../ 也要被挡在 scripts/ 之内，而不是去读别的文件。"""
    await register(client, "root@example.com")
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "secret.py").write_text("print('pwned')", encoding="utf-8")

    response = await client.post(
        "/api/subscriptions",
        json={
            "url": "https://example.com/script",
            "source_type": "script",
            "source_config": {"script": "../secret.py"},
        },
    )

    assert response.status_code == 400
    assert "scripts/" in response.json()["detail"]
