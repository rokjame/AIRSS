"""迁移执行器：以 PRAGMA user_version 为版本号，整段事务提交。

注意 sqlite3.executescript 在执行前会隐式提交任何挂起的事务，
所以不能在它外面包 BEGIN —— 事务边界必须写进脚本本身。
"""

from __future__ import annotations

import logging
import sqlite3

from airss.store.schema import MIGRATIONS

log = logging.getLogger(__name__)


def current_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0


def pending_versions(conn: sqlite3.Connection) -> list[int]:
    applied = current_version(conn)
    return [version for version, _, _ in MIGRATIONS if version > applied]


def supported_version() -> int:
    return max(version for version, _, _ in MIGRATIONS)


def migrate(conn: sqlite3.Connection) -> int:
    """按序应用未执行的迁移，返回最终版本号。

    每段迁移从 BEGIN IMMEDIATE 到 COMMIT 是一个事务，中途失败整体回滚，
    因此中断后重跑是安全的。
    """
    applied = current_version(conn)
    for version, description, sql in MIGRATIONS:
        if version <= applied:
            continue
        log.info("应用迁移 v%d：%s", version, description)
        # PRAGMA 不接受参数绑定，版本号来自代码常量，不来自外部输入
        script = (
            "BEGIN IMMEDIATE;\n"
            f"{sql}\n"
            f"PRAGMA user_version = {int(version)};\n"
            "COMMIT;\n"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            log.exception("迁移 v%d 失败，已回滚", version)
            raise
        applied = version
    return applied


def assert_not_downgraded(conn: sqlite3.Connection) -> None:
    """库版本高于代码支持的版本时拒绝启动，避免旧程序写坏新库。"""
    applied = current_version(conn)
    supported = supported_version()
    if applied > supported:
        raise RuntimeError(
            f"数据库版本 {applied} 高于本程序支持的 {supported}。"
            f"请升级程序，或从备份恢复旧数据库。"
        )
