"""认证接口的 HTTP 层测试：Cookie、状态码、越权。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.auth.tokens import COOKIE_NAME
from airss.config import Config
from airss.main import create_app

STRONG = "a-long-enough-password"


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


async def register(client: httpx.AsyncClient, email: str, password: str = STRONG):
    return await client.post(
        "/api/auth/register", json={"email": email, "password": password}
    )


async def test_status_reports_setup_needed_on_empty_instance(client: httpx.AsyncClient):
    response = await client.get("/api/auth/status")
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is False
    assert body["needs_setup"] is True


async def test_register_creates_admin_and_sets_cookie(client: httpx.AsyncClient):
    response = await register(client, "admin@example.com")
    assert response.status_code == 201
    assert response.json()["role"] == "admin"

    cookie = response.cookies.get(COOKIE_NAME)
    assert cookie
    # httpOnly 不能通过脚本读取，必须由服务端显式标注
    assert "httponly" in response.headers["set-cookie"].lower()


async def test_register_second_user_is_member(client: httpx.AsyncClient):
    await register(client, "admin@example.com")
    response = await register(client, "member@example.com")
    assert response.json()["role"] == "member"


async def test_duplicate_email_returns_409(client: httpx.AsyncClient):
    await register(client, "a@example.com")
    response = await register(client, "A@Example.com")
    assert response.status_code == 409


async def test_short_password_returns_400(client: httpx.AsyncClient):
    response = await register(client, "a@example.com", password="short")
    assert response.status_code == 400
    assert "至少 8 位" in response.json()["detail"]


async def test_protected_endpoint_requires_login(client: httpx.AsyncClient):
    response = await client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["detail"] == "请先登录"


async def test_login_then_me(client: httpx.AsyncClient):
    await register(client, "a@example.com")
    await client.post("/api/auth/logout")

    response = await client.post(
        "/api/auth/login", json={"email": "a@example.com", "password": STRONG}
    )
    assert response.status_code == 200

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "a@example.com"


async def test_login_failures_look_identical(client: httpx.AsyncClient):
    await register(client, "a@example.com")
    await client.post("/api/auth/logout")

    wrong_password = await client.post(
        "/api/auth/login", json={"email": "a@example.com", "password": "wrong-password"}
    )
    no_such_user = await client.post(
        "/api/auth/login", json={"email": "ghost@example.com", "password": STRONG}
    )

    assert wrong_password.status_code == no_such_user.status_code == 401
    assert wrong_password.json() == no_such_user.json()


async def test_logout_revokes_session(client: httpx.AsyncClient):
    await register(client, "a@example.com")
    assert (await client.get("/api/auth/me")).status_code == 200

    logout = await client.post("/api/auth/logout")
    assert logout.status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_member_cannot_reach_admin_endpoints(client: httpx.AsyncClient):
    await register(client, "admin@example.com")
    await client.post("/api/auth/logout")
    await register(client, "member@example.com")

    for method, url in [
        ("get", "/api/admin/users"),
        ("get", "/api/admin/settings"),
    ]:
        response = await client.request(method, url)
        assert response.status_code == 403, url


async def test_admin_can_reach_admin_endpoints(client: httpx.AsyncClient):
    await register(client, "admin@example.com")

    assert (await client.get("/api/admin/users")).status_code == 200
    settings = await client.get("/api/admin/settings")
    assert settings.status_code == 200
    assert settings.json()["user_count"] == 1


async def test_body_user_id_is_ignored(client: httpx.AsyncClient):
    """构造携带他人 id 的请求，身份必须仍按会话用户处理。"""
    await register(client, "admin@example.com")
    await client.post("/api/auth/logout")
    await register(client, "member@example.com")

    response = await client.post(
        "/api/auth/login",
        json={"email": "member@example.com", "password": STRONG, "user_id": 1, "role": "admin"},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "member"
    assert response.json()["email"] == "member@example.com"


async def test_registration_can_be_closed_by_admin(client: httpx.AsyncClient):
    await register(client, "admin@example.com")
    await client.put("/api/admin/settings/registration", json={"open": False})

    status = (await client.get("/api/auth/status")).json()
    assert status["registration_open"] is False
    assert status["needs_setup"] is False

    closed = await register(client, "other@example.com")
    assert closed.status_code == 403


async def test_secure_cookie_flag_follows_config(client: httpx.AsyncClient):
    """cookie_secure=False 时不应该带 Secure，否则纯 HTTP 部署登录不上。"""
    response = await register(client, "a@example.com")
    assert "secure" not in response.headers["set-cookie"].lower().replace("samesite", "")
