"""共享测试夹具。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio

from airss.store import Database, FrozenClock, migrate


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "test.db")
    database.connect()
    migrate(database.write_conn)
    try:
        yield database
    finally:
        database.close()


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock()
