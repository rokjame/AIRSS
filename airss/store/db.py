"""数据库连接管理。

设计要点：
- 1 个写连接串行化所有写入，8 个读连接服务只读查询。
- 每个连接都必须设 isolation_level=None，否则 sqlite3 会在 INSERT 前
  隐式开启事务，导致事务边界不可控。
- 结果行转成 sqlite3.Row，既支持按名字取列，也可按索引取。
- 关闭连接前必须等在途操作结束：`asyncio.to_thread` 取消只取消等待方，
  工作线程还在跑；此时 close() 释放连接对象，线程再访问就是访问已释放内存
  （Windows 上表现为 access violation，进程直接消失）。
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

log = logging.getLogger(__name__)

T = TypeVar("T")

# 读取连接数。与 asyncio.to_thread 的默认线程池（min(32, cpu+4)）配合时，
# 需保证并发读不会超过这个数，否则多出的线程会等锁。
READ_CONNECTIONS = 8

# 关闭时等在途操作的上限。超过就记警告继续关——宁可留下一个可能被截断的
# 操作，也不要在退出路径上无限挂住。
CLOSE_WAIT_SECONDS = 5.0

PRAGMAS = (
    "PRAGMA busy_timeout = 5000",
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA cache_size = -8000",
)


class Database:
    """连接集合。写连接单线程独占，读连接轮转使用。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._write_conn: sqlite3.Connection | None = None
        self._read_conns: list[sqlite3.Connection] = []
        self._read_cursor = 0
        self._write_lock = asyncio.Lock()
        # 在途线程操作计数。线程无法取消，只能等它自己跑完。
        self._pending = 0
        self._pending_lock = threading.Lock()

    # ---- 生命周期 ----

    def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_conn = self._open()
        self._read_conns = [self._open() for _ in range(READ_CONNECTIONS)]
        log.info(
            "数据库已连接：%s（1 写 + %d 读）", self.path, len(self._read_conns)
        )

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.path,
            isolation_level=None,  # 关键：关掉隐式事务
            check_same_thread=False,
            timeout=5.0,
        )
        conn.row_factory = sqlite3.Row
        for pragma in PRAGMAS:
            conn.execute(pragma)
        return conn

    def close(self) -> None:
        # 先等在途线程操作结束：连接被关掉后线程再访问就是访问已释放内存
        self._wait_pending()
        if self._write_conn is not None:
            # 关闭前做一次 checkpoint，把 -wal 合并回主库，
            # 否则 docker stop 后会留下需要重放的 WAL 文件。
            try:
                self._write_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error as exc:
                log.warning("关闭前 checkpoint 失败：%s", exc)
            self._write_conn.close()
            self._write_conn = None
        for conn in self._read_conns:
            conn.close()
        self._read_conns.clear()
        log.info("数据库连接已关闭")

    # ---- 同步原语（在线程池里执行） ----

    @property
    def write_conn(self) -> sqlite3.Connection:
        if self._write_conn is None:
            raise RuntimeError("数据库未连接，请先调用 connect()")
        return self._write_conn

    def read_conn(self) -> sqlite3.Connection:
        if not self._read_conns:
            raise RuntimeError("数据库未连接，请先调用 connect()")
        conn = self._read_conns[self._read_cursor]
        self._read_cursor = (self._read_cursor + 1) % len(self._read_conns)
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """写事务。BEGIN IMMEDIATE 一开始就取写锁，避免 WAL 下的升级失败。"""
        conn = self.write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    # ---- 异步包装 ----

    async def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        """单条写入。调用方保证已在写连接内串行。"""
        async with self._write_lock:
            await self._to_thread(partial(self._execute_sync, sql, params))

    def _execute_sync(self, sql: str, params: tuple[Any, ...]) -> None:
        with self.transaction() as conn:
            conn.execute(sql, params)

    async def execute_many(self, sql: str, rows: list[tuple[Any, ...]]) -> int:
        """批量写入，整批一个事务（all-or-nothing）。"""
        if not rows:
            return 0
        async with self._write_lock:
            return await self._to_thread(partial(self._execute_many_sync, sql, rows))

    def _execute_many_sync(self, sql: str, rows: list[tuple[Any, ...]]) -> int:
        with self.transaction() as conn:
            conn.executemany(sql, rows)
        return len(rows)

    async def fetch_all(
        self, sql: str, params: tuple[Any, ...] = ()
    ) -> list[sqlite3.Row]:
        return await self._to_thread(partial(self._fetch_all_sync, sql, params))

    def _fetch_all_sync(self, sql: str, params: tuple[Any, ...]) -> list[sqlite3.Row]:
        return list(self.read_conn().execute(sql, params).fetchall())

    async def fetch_one(
        self, sql: str, params: tuple[Any, ...] = ()
    ) -> sqlite3.Row | None:
        return await self._to_thread(partial(self._fetch_one_sync, sql, params))

    def _fetch_one_sync(self, sql: str, params: tuple[Any, ...]) -> sqlite3.Row | None:
        return self.read_conn().execute(sql, params).fetchone()

    async def run_write(self, fn: Any, *args: Any) -> Any:
        """把任意写函数放进写锁与线程池里执行。

        用于需要多语句原子操作的场景；fn 接收一个已完成 BEGIN IMMEDIATE 的连接。
        """
        async with self._write_lock:
            return await self._to_thread(partial(self._run_in_tx, fn, *args))

    def _run_in_tx(self, fn: Any, *args: Any) -> Any:
        with self.transaction() as conn:
            return fn(conn, *args)

    async def run_read(self, fn: Any, *args: Any) -> Any:
        return await self._to_thread(partial(fn, *args))

    async def run_read_conn(self, fn: Any, *args: Any) -> Any:
        """把需要连接对象的读函数放进线程池执行。

        `run_read` 只传参数不传连接，适合纯计算；但批量取 BLOB 并在
        线程里转成 numpy 的场景需要连接本身，否则转换会落回事件循环。
        """
        conn = self.read_conn()
        return await self._to_thread(partial(fn, conn, *args))

    async def vacuum(self) -> None:
        """回收已删除数据占用的页。

        DELETE 只把页标成空闲，文件不会变小；只有 VACUUM 会重写整个库。
        它不能在事务里跑（sqlite3 会报 "cannot VACUUM from within a
        transaction"），所以这里单独拿写锁、不包事务。
        """
        async with self._write_lock:
            await self._to_thread(partial(self.write_conn.execute, "VACUUM"))

    async def optimize(self) -> None:
        """更新查询规划器用的统计信息。

        不做这一步时规划器只能按内置的启发式猜该走哪个索引；数据分布一变
        （某个源突然涨到几万篇、收藏从几十条变成几千条），猜错的代价就是全表扫。
        `PRAGMA optimize` 只在统计过期时才真正 ANALYZE，平时只是一次代价极小的
        检查，所以可以放心地定期跑。

        它要写 sqlite_stat1，仍然算写入，必须和别的写操作串行。
        """
        async with self._write_lock:
            await self._to_thread(partial(self.write_conn.execute, "PRAGMA optimize"))

    # ---- 线程调度 ----

    async def _to_thread(self, fn: Any) -> Any:
        """带计数的 `to_thread`。

        `asyncio.to_thread` 被取消时只取消等待方，工作线程还在用连接跑；
        如果这时 `close()` 已经把连接关掉，线程就会访问已释放的内存
        （Windows 上是 access violation，进程直接消失）。所以每次投递
        都记一笔，`close()` 前等它归零。
        """
        with self._pending_lock:
            self._pending += 1
        try:
            return await asyncio.to_thread(fn)
        finally:
            with self._pending_lock:
                self._pending -= 1

    def _wait_pending(self, timeout: float = CLOSE_WAIT_SECONDS) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._pending_lock:
                if self._pending == 0:
                    return
            time.sleep(0.005)
        with self._pending_lock:
            remaining = self._pending
        if remaining:
            log.warning("关闭数据库时仍有 %d 个线程操作未结束，继续关闭", remaining)
