"""应用组装：配置 → 存储 → 调度 → FastAPI。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
from collections.abc import AsyncIterator

from fastapi import FastAPI

from airss.api import (
    admin_routes,
    ai_reader_routes,
    ai_routes,
    article_routes,
    auth_routes,
    batch_routes,
    kb_routes,
    media_routes,
    notification_routes,
    opml_routes,
    reading_routes,
    rule_routes,
    search_routes,
    settings_routes,
    storage_routes,
    subscription_routes,
    webpage_routes,
)
from airss.api.static_files import register_static_routes
from airss.ai.crypto import KEY_FILENAME, SecretBox
from airss.config import Config, ConfigError, load_config
from airss.feed.backfill import Backfill
from airss.feed.scheduler import Scheduler
from airss.feed import media
from airss.feed import ssrf
from airss.feed import webpage
from airss.job import store as job_store
from airss.lifecycle import Lifecycle
from airss.search.pipeline import Pipeline
from airss.store import Database, FrozenClock, SystemClock, migrate, supported_version

log = logging.getLogger(__name__)


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        stream=sys.stdout,
    )


def assert_single_worker() -> None:
    """调度器与写连接都是进程内状态，多 worker 会各抓一遍并争抢同一数据库文件。"""
    workers = os.environ.get("WEB_CONCURRENCY")
    if workers and workers != "1":
        raise SystemExit(
            f"WEB_CONCURRENCY={workers}，但 AIRSS 只支持单进程。"
            "多个 worker 会让每个进程各起一套调度器，同一个源被重复抓取，"
            "且多个写连接争抢同一个 SQLite 文件。请设 WEB_CONCURRENCY=1。"
        )


def _install_signal_handlers(lifecycle: Lifecycle) -> None:
    """把 SIGTERM/SIGINT 转成正常退出。

    uvicorn 自己会处理这两个信号，但它只等 HTTP 请求结束，不等我们的
    后台任务。这里额外注册一个 handler，让生命周期收尾先跑。
    """
    loop = asyncio.get_running_loop()

    def request_shutdown(signame: str) -> None:
        if lifecycle.closing.is_set():
            return
        log.info("收到 %s，开始优雅退出", signame)
        lifecycle.closing.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, request_shutdown, sig.name)
        except NotImplementedError:
            # Windows 的事件循环不支持 add_signal_handler
            pass


def create_app(config: Config | None = None) -> FastAPI:
    """构造应用。

    配置延迟到 lifespan 内解析：import 时读 sys.argv 会把 uvicorn 的
    启动参数当成自己的参数，导致「unrecognized arguments」。
    """

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg = config if config is not None else load_config([])
        cfg.ensure_dirs()

        lifecycle = Lifecycle()
        _install_signal_handlers(lifecycle)

        db = Database(cfg.db_path)
        db.connect()

        # 数据库最后关：后台任务可能还在写，先关会丢数据
        lifecycle.register("数据库", db.close)
        # 图片代理的连接池与数据库一样，收尾时必须显式关闭
        lifecycle.register("图片缓存", media.close_client)
        # 原网页代理另有一套连接池（超时与图片不同），同样要收
        lifecycle.register("网页代理", webpage.close_client)

        try:
            applied = await asyncio.to_thread(migrate, db.write_conn)
            log.info(
                "实例 %s 启动，数据目录 %s，schema v%d（程序支持 v%d）",
                cfg.instance_name,
                cfg.data_dir,
                applied,
                supported_version(),
            )
            app.state.config = cfg
            app.state.db = db
            app.state.clock = SystemClock()
            app.state.lifecycle = lifecycle
            # 主密钥与数据库分文件存放，只拿到库文件解不出密钥
            app.state.secret_box = SecretBox(cfg.data_dir / KEY_FILENAME)

            # 上个进程留下的 running 任务不可能再继续，标成失败让前端停止等待
            interrupted = await job_store.mark_interrupted(db, now=app.state.clock.now())
            if interrupted:
                log.warning("有 %d 个后台任务因重启被中断", interrupted)

            # 抓取策略要先就绪：调度器第一次刷新就要按它判断能不能连内网
            allow_private = await ssrf.load_policy(db)
            log.info(
                "抓取策略：%s",
                "允许内网与自建源" if allow_private else "仅公网标准端口",
            )

            # 调度器在最后启动：迁移完成、密钥就绪之后才开始碰数据
            pipeline = Pipeline(db, app.state.secret_box, clock=app.state.clock)
            backfill = Backfill(db, app.state.clock)
            scheduler = Scheduler(
                db,
                app.state.clock,
                concurrency=cfg.fetch_concurrency,
                pipeline=pipeline,
                backfill=backfill,
                data_dir=cfg.data_dir,
            )
            scheduler.start(lifecycle)
            app.state.scheduler = scheduler
            app.state.pipeline = pipeline
            app.state.backfill = backfill

            yield
        finally:
            log.info("开始收尾")
            await lifecycle.shutdown()
            log.info("收尾完成")

    app = FastAPI(
        title="AIRSS",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        db: Database = app.state.db
        row = await db.fetch_one("PRAGMA user_version")
        return {
            "status": "ok",
            "instance": app.state.config.instance_name,
            "schema_version": int(row[0]) if row else 0,
        }

    app.include_router(auth_routes.router)
    app.include_router(admin_routes.router)
    app.include_router(ai_routes.router)
    app.include_router(ai_reader_routes.router)
    app.include_router(search_routes.router)
    app.include_router(batch_routes.router)
    app.include_router(article_routes.router)
    app.include_router(subscription_routes.router)
    app.include_router(opml_routes.router)
    app.include_router(kb_routes.router)
    app.include_router(rule_routes.router)
    app.include_router(storage_routes.router)
    app.include_router(media_routes.router)
    app.include_router(webpage_routes.router)
    app.include_router(reading_routes.router)
    app.include_router(notification_routes.router)
    app.include_router(settings_routes.router)

    # 静态路由最后注册：/{path:path} 会吃掉之后注册的所有路由
    register_static_routes(app)

    return app


app = create_app()


def main() -> None:
    assert_single_worker()
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        raise SystemExit(2) from None

    configure_logging(cfg.log_level)

    import uvicorn

    uvicorn.run(
        create_app(cfg),
        host=cfg.host,
        port=cfg.port,
        log_level=cfg.log_level,
        workers=1,
        timeout_graceful_shutdown=int(os.environ.get("AIRSS_SHUTDOWN_TIMEOUT", "25")),
    )


if __name__ == "__main__":
    main()
