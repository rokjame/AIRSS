"""托管前端构建产物，并为单页应用回退到 index.html。

路由在启动时注册，但目录在请求时才从 app.state.config 读取——配置要到
lifespan 里才解析（见 main.create_app）。
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response

log = logging.getLogger(__name__)


def register_static_routes(app: FastAPI) -> None:
    """注册 / 与兜底路由。必须在所有 /api 路由之后调用。"""

    @app.get("/", include_in_schema=False, response_model=None)
    async def index_page(request: Request) -> Response:
        static_dir = _static_dir(request)
        index = static_dir / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "前端尚未构建。开发期用 npm run dev，部署前执行 npm run build。",
                status_code=503,
            )
        return FileResponse(index)

    @app.get("/{path:path}", include_in_schema=False, response_model=None)
    async def static_or_spa(request: Request, path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="接口不存在")

        static_dir = _static_dir(request)
        index = static_dir / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=404, detail="资源不存在")

        candidate = (static_dir / path).resolve()
        # 目录穿越防护：解析后必须仍在根目录内
        if not candidate.is_relative_to(static_dir):
            raise HTTPException(status_code=404, detail="资源不存在")
        if candidate.is_file():
            return FileResponse(candidate)
        # 前端路由（如 /settings）交给单页应用自己解析
        return FileResponse(index)


def _static_dir(request: Request) -> Path:
    config = getattr(request.app.state, "config", None)
    if config is None:
        return Path("/nonexistent-airss-static")
    resolved: Path = config.resolved_static_dir.resolve()
    return resolved
