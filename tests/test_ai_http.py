"""AI 接口的 HTTP 层：配置存取、掩码、降级、用量。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from airss.ai import config as ai_config
from airss.ai.openai_compatible import OpenAICompatibleProvider
from airss.auth.tokens import COOKIE_NAME
from airss.config import Config
from airss.main import create_app
from tests.fake_upstream import FakeUpstream, error_response, openai_completion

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


async def login_admin(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/auth/register", json={"email": "admin@example.com", "password": STRONG}
    )
    assert response.status_code == 201
    assert response.cookies.get(COOKIE_NAME)


async def login_member(client: httpx.AsyncClient, *, second: bool = True) -> None:
    if second:
        await login_admin(client)
        await client.post("/api/auth/logout")
    response = await client.post(
        "/api/auth/register", json={"email": "member@example.com", "password": STRONG}
    )
    assert response.status_code == 201


@pytest.mark.asyncio
async def test_unauthenticated_user_cannot_read_config(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/admin/ai/config")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_member_cannot_read_config(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    # 第一个用户必然是 admin，这里换成真正的 member
    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "second@example.com", "password": STRONG}
    )
    response = await client.get("/api/admin/ai/config")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_config_starts_unconfigured(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.get("/api/admin/ai/config")
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is False
    assert body["api_key"] == ""
    assert body["api_key_set"] is False


@pytest.mark.asyncio
async def test_saving_config_never_returns_plaintext_key(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.put(
        "/api/admin/ai/config",
        json={
            "provider": "openai_compatible",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-super-secret-key",
            "models": {"default": "gpt-4o-mini"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["api_key_set"] is True
    assert "super-secret" not in response.text

    # 再读一次也不该出现明文
    again = await client.get("/api/admin/ai/config")
    assert "super-secret" not in again.text
    assert again.json()["api_key_set"] is True


@pytest.mark.asyncio
async def test_masked_key_is_not_overwritten(client: httpx.AsyncClient) -> None:
    """前端把掩码提交回来时不能覆盖真钥匙。"""
    await login_admin(client)
    await client.put(
        "/api/admin/ai/config",
        json={
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-abcdefghijklmnop",
            "models": {"default": "gpt-4o-mini"},
        },
    )
    masked = (await client.get("/api/admin/ai/config")).json()["api_key"]

    await client.put(
        "/api/admin/ai/config",
        json={"api_key": masked, "monthly_budget_micros": 2_500_000},
    )

    body = (await client.get("/api/admin/ai/config")).json()
    assert body["monthly_budget_micros"] == 2_500_000
    # 密钥仍然可用：读回来的掩码首尾仍是原来的字符
    assert body["api_key"].startswith("sk-a")
    assert body["api_key"].endswith("mnop")


@pytest.mark.asyncio
async def test_ai_status_is_disabled_when_unconfigured(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    response = await client.get("/api/ai/status")
    assert response.status_code == 200
    assert response.json()["enabled"] is False


@pytest.mark.asyncio
async def test_usage_starts_at_zero(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.get("/api/admin/ai/usage")
    assert response.status_code == 200
    body = response.json()
    assert body["month_spent_micros"] == 0
    assert body["features"] == []


@pytest.mark.asyncio
async def test_test_endpoint_reports_missing_config(client: httpx.AsyncClient) -> None:
    await login_admin(client)
    response = await client.post("/api/admin/ai/test")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "模型" in body["message"] or "地址" in body["message"]


@pytest.mark.asyncio
async def test_clear_cache_requires_admin(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "second@example.com", "password": STRONG}
    )
    response = await client.delete("/api/admin/ai/cache")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_summary_degrades_without_ai(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    response = await client.post("/api/ai/articles/1/summary", json={"detailed": False})
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert body["text"] == ""
    assert body["reason"]


@pytest.mark.asyncio
async def test_summary_stream_is_503_without_ai(client: httpx.AsyncClient) -> None:
    """流式接口没法在开流后改状态码，所以必须在开流前拦住。"""
    await login_member(client, second=False)
    response = await client.post("/api/ai/articles/1/summary/stream")
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_translate_degrades_without_ai(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    response = await client.post("/api/ai/articles/1/translate", json={})
    assert response.status_code == 200
    assert response.json()["enabled"] is False


@pytest.mark.asyncio
async def test_ask_requires_question(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    response = await client.post("/api/ai/articles/1/ask", json={"question": "  "})
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_config_survives_reload(tmp_path: Path) -> None:
    """重启后配置还在，且密钥仍能解出来。"""
    config = Config(
        data_dir=tmp_path / "data", static_dir=tmp_path / "no-static", cookie_secure=False
    )

    app = create_app(config)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            await c.post(
                "/api/auth/register", json={"email": "a@b.com", "password": STRONG}
            )
            await c.put(
                "/api/admin/ai/config",
                json={
                    "base_url": "https://api.example.com/v1",
                    "api_key": "sk-keep-me-please",
                    "models": {"default": "gpt-4o-mini"},
                },
            )

    app2 = create_app(config)
    async with app2.router.lifespan_context(app2):
        loaded = await ai_config.load(app2.state.db, app2.state.secret_box)
        assert loaded.api_key == "sk-keep-me-please"
        assert loaded.configured is True


@pytest.mark.asyncio
async def test_test_endpoint_hits_upstream(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """连通性测试要真打一次上游，不能只看配置字段齐不齐。"""
    await login_admin(client)
    await client.put(
        "/api/admin/ai/config",
        json={
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-x",
            "models": {"default": "gpt-4o-mini"},
        },
    )

    upstream = FakeUpstream(lambda request: openai_completion("ok", model="gpt-4o-mini"))

    def fake_build(cfg, *, feature="", client=None):  # type: ignore[no-untyped-def]
        return OpenAICompatibleProvider(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model=cfg.models.default,
            client=upstream.client,
        )

    monkeypatch.setattr(ai_config, "build_provider", fake_build)

    response = await client.post("/api/admin/ai/test")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["model"] == "gpt-4o-mini"
    assert upstream.calls == 1

    # 测试请求本身也计入用量
    usage = (await client.get("/api/admin/ai/usage")).json()
    assert any(item["feature"] == "test" for item in usage["features"])


@pytest.mark.asyncio
async def test_models_endpoint_returns_upstream_list(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """设置页要下拉选模型，这个接口把上游清单原样递回去。"""
    await login_admin(client)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": [{"id": "gpt-4o-mini"}, {"id": "o3-mini"}]},
        )

    upstream = FakeUpstream(handler)

    def fake_build(cfg, *, feature="", client=None):  # type: ignore[no-untyped-def]
        return OpenAICompatibleProvider(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model=cfg.models.default,
            client=upstream.client,
        )

    monkeypatch.setattr(ai_config, "build_provider", fake_build)

    # 允许用还没保存的表单值：管理员改完地址会先看一眼再存
    response = await client.post(
        "/api/admin/ai/models",
        json={"base_url": "https://api.example.com/v1", "api_key": "sk-x"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["models"] == ["gpt-4o-mini", "o3-mini"]
    assert upstream.calls == 1


@pytest.mark.asyncio
async def test_models_endpoint_requires_base_url(client: httpx.AsyncClient) -> None:
    """没填地址时说清缺什么，不要抛 500。"""
    await login_admin(client)
    response = await client.post("/api/admin/ai/models", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "地址" in body["message"]


@pytest.mark.asyncio
async def test_models_endpoint_reports_upstream_failure(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上游没有 /models 时要给可读提示，前端好直接显示。"""
    await login_admin(client)
    await client.put(
        "/api/admin/ai/config",
        json={
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-x",
            "models": {"default": "gpt-4o-mini"},
        },
    )

    upstream = FakeUpstream(lambda r: error_response(404, "not found"))

    def fake_build(cfg, *, feature="", client=None):  # type: ignore[no-untyped-def]
        return OpenAICompatibleProvider(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model=cfg.models.default,
            client=upstream.client,
        )

    monkeypatch.setattr(ai_config, "build_provider", fake_build)

    response = await client.post("/api/admin/ai/models", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "模型清单" in body["message"]


@pytest.mark.asyncio
async def test_models_endpoint_requires_admin(client: httpx.AsyncClient) -> None:
    await login_member(client, second=False)
    await client.post("/api/auth/logout")
    await client.post(
        "/api/auth/register", json={"email": "second@example.com", "password": STRONG}
    )
    response = await client.post("/api/admin/ai/models", json={})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_test_endpoint_accepts_unsaved_form_values(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """设置页点「测试 API 连通性」可直接测未保存的地址/模型/清除密钥状态，且掩码密钥沿用库中真值。"""
    await login_admin(client)
    await client.put(
        "/api/admin/ai/config",
        json={
            "provider": "openai_compatible",
            "base_url": "https://old.example.com/v1",
            "api_key": "sk-saved-secret",
            "models": {"default": "old-model"},
        },
    )
    masked_key = (await client.get("/api/admin/ai/config")).json()["api_key"]

    captured: list[tuple[str, str, str, str]] = []
    upstream = FakeUpstream(lambda r: openai_completion("ok", model="draft-model"))

    def fake_build(cfg, *, feature="", client=None):  # type: ignore[no-untyped-def]
        captured.append((cfg.provider, cfg.base_url, cfg.api_key, cfg.models.default))
        return OpenAICompatibleProvider(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model=cfg.models.default,
            client=upstream.client,
        )

    monkeypatch.setattr(ai_config, "build_provider", fake_build)

    # 未保存的新地址 + 新模型 + 掩码密钥：沿用库里真钥但用新地址与新模型探测
    response = await client.post(
        "/api/admin/ai/test",
        json={
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:8787/v1",
            "api_key": masked_key,
            "model": "draft-model",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured[-1] == (
        "openai_compatible",
        "http://127.0.0.1:8787/v1",
        "sk-saved-secret",
        "draft-model",
    )

    # clear_api_key=True 时应覆盖库里已存密钥为空字符串
    response2 = await client.post(
        "/api/admin/ai/test",
        json={
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:8787/v1",
            "clear_api_key": True,
            "model": "draft-model",
        },
    )
    assert response2.status_code == 200
    assert captured[-1][2] == ""

    # 显式清空服务地址或模型时不应默默回落到旧配置
    response3 = await client.post(
        "/api/admin/ai/test",
        json={"base_url": "", "model": "draft-model"},
    )
    assert response3.status_code == 200
    assert response3.json()["ok"] is False
