"""过滤规则的 HTTP 层测试：建规则、改、删、排序、补应用。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest_asyncio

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


async def register(client: httpx.AsyncClient, email: str) -> int:
    response = await client.post(
        "/api/auth/register", json={"email": email, "password": STRONG}
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def test_rules_crud(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    created = await client.post(
        "/api/rules",
        json={
            "name": "隐藏招聘",
            "conditions": [
                {"field": "article_title", "operator": "contains", "values": ["招聘"]}
            ],
            "actions": ["hide"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    rule_id = body["rule"]["id"]
    assert body["rule"]["name"] == "隐藏招聘"
    assert body["rule"]["enabled"] is True
    assert body["applied"] == 0

    listed = await client.get("/api/rules")
    assert listed.status_code == 200
    meta = listed.json()
    assert [item["id"] for item in meta["rules"]] == [rule_id]
    # 前端要靠这三个列表渲染下拉框，不能空
    assert "article_title" in meta["fields"]
    assert "hide" in meta["actions"]
    assert "regex" in meta["text_operators"]
    assert "before" in meta["date_operators"]

    patched = await client.patch(
        f"/api/rules/{rule_id}", json={"name": "隐藏招聘信息", "enabled": False}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "隐藏招聘信息"
    assert patched.json()["enabled"] is False
    # 只改名字不该把条件弄丢
    assert patched.json()["conditions"][0]["values"] == ["招聘"]

    deleted = await client.delete(f"/api/rules/{rule_id}")
    assert deleted.status_code == 200
    assert (await client.get("/api/rules")).json()["rules"] == []


async def test_rules_reject_bad_input(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")

    empty_name = await client.post(
        "/api/rules", json={"name": "  ", "conditions": [], "actions": ["hide"]}
    )
    assert empty_name.status_code == 400

    no_action = await client.post(
        "/api/rules", json={"name": "空动作", "conditions": [], "actions": []}
    )
    assert no_action.status_code == 400

    bad_field = await client.post(
        "/api/rules",
        json={
            "name": "坏字段",
            "conditions": [{"field": "nope", "operator": "contains", "values": ["x"]}],
            "actions": ["hide"],
        },
    )
    assert bad_field.status_code == 400

    bad_regex = await client.post(
        "/api/rules",
        json={
            "name": "坏正则",
            "conditions": [
                {"field": "article_title", "operator": "regex", "values": ["["]}
            ],
            "actions": ["hide"],
        },
    )
    assert bad_regex.status_code == 400


async def test_rules_are_isolated_per_user(client: httpx.AsyncClient) -> None:
    await register(client, "a@example.com")
    created = await client.post(
        "/api/rules", json={"name": "A 的规则", "conditions": [], "actions": ["hide"]}
    )
    assert created.status_code == 201
    mine = created.json()["rule"]["id"]

    await client.post("/api/auth/logout")
    await register(client, "b@example.com")
    assert (await client.get("/api/rules")).json()["rules"] == []
    # 拿别人的 id 也改不动
    assert (await client.delete(f"/api/rules/{mine}")).status_code == 404


async def test_reorder_rules(client: httpx.AsyncClient) -> None:
    await register(client, "reader@example.com")
    ids: list[int] = []
    for name in ("一", "二", "三"):
        response = await client.post(
            "/api/rules", json={"name": name, "conditions": [], "actions": ["favorite"]}
        )
        assert response.status_code == 201
        ids.append(response.json()["rule"]["id"])

    moved = await client.post("/api/rules/reorder", json={"rule_ids": [ids[2], ids[0], ids[1]]})
    assert moved.status_code == 200
    order = [item["id"] for item in (await client.get("/api/rules")).json()["rules"]]
    assert order == [ids[2], ids[0], ids[1]]

    # 少传一条要被拒，否则前端漏传会把规则顺序打乱
    partial = await client.post("/api/rules/reorder", json={"rule_ids": [ids[0]]})
    assert partial.status_code == 400
