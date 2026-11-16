"""可见性过滤。

多用户系统里最容易出错的地方：某个查询忘了带可见性条件，就泄露了别人的私有源。
所以这里不提供"裸查 feeds"的入口，所有面向用户的查询都必须经过
`visibility_clause()`，并且单元测试直接断言生成的 SQL 含这个词。

规则：public 源所有人可见，private 源只有 owner 可见。
"""

from __future__ import annotations

VISIBILITY_CLAUSE = "(f.visibility = 'public' OR f.owner_id = ?)"


def visibility_params(user_id: int) -> tuple[int]:
    return (user_id,)


def visibility_clause(alias: str = "f") -> str:
    """生成可见性条件。alias 用于多表 JOIN 时指定 feeds 的别名。"""
    return f"({alias}.visibility = 'public' OR {alias}.owner_id = ?)"
