import httpx
import pytest

from airss.config import Config
from airss.main import create_app


@pytest.fixture
def static_dir(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><div id=app></div>", encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    return root


async def _get(app, url):
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(url)


async def test_serves_index_at_root(tmp_path, static_dir):
    app = create_app(Config(data_dir=tmp_path / "data", static_dir=static_dir))
    response = await _get(app, "/")
    assert response.status_code == 200
    assert "id=app" in response.text


async def test_serves_hashed_assets(tmp_path, static_dir):
    app = create_app(Config(data_dir=tmp_path / "data", static_dir=static_dir))
    response = await _get(app, "/assets/app.js")
    assert response.status_code == 200
    assert "console.log" in response.text


async def test_unknown_path_falls_back_to_index(tmp_path, static_dir):
    """前端路由（如 /settings/ai）刷新时必须返回 index.html，否则 404。"""
    app = create_app(Config(data_dir=tmp_path / "data", static_dir=static_dir))
    response = await _get(app, "/settings/ai")
    assert response.status_code == 200
    assert "id=app" in response.text


async def test_api_paths_do_not_fall_back(tmp_path, static_dir):
    app = create_app(Config(data_dir=tmp_path / "data", static_dir=static_dir))
    response = await _get(app, "/api/unknown")
    assert response.status_code == 404


async def test_directory_traversal_is_rejected(tmp_path, static_dir):
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")
    app = create_app(Config(data_dir=tmp_path / "data", static_dir=static_dir))
    # 用百分号编码绕过客户端自身的路径规范化，确保真的走到服务端解析
    for path in ("/%2e%2e/secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt"):
        response = await _get(app, path)
        assert response.status_code == 404
        assert "nope" not in response.text


async def test_missing_build_reports_503(tmp_path):
    app = create_app(
        Config(data_dir=tmp_path / "data", static_dir=tmp_path / "absent")
    )
    response = await _get(app, "/")
    assert response.status_code == 503
    assert "npm run build" in response.text
