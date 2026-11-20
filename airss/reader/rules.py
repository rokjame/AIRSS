"""过滤规则：按条件给文章自动打状态。

设计上抄了 MrRSS 的 `internal/rules/engine.go`，但改动了两处：

**每条规则属于一个用户**，而不是全局一份。AIRSS 是多用户服务端，同一个源
被多个人订阅，A 的规则不该影响 B 的未读角标。因此规则存在 `rules` 表里按
`user_id` 隔离，应用时也要按订阅者逐个求值。

**只应用第一条命中的规则**（按 position、id 排序）。这条也来自 MrRSS：多条
规则的动作用在文章上会互相打架（一条 `favorite`、一条 `unfavorite`），而
用户几乎无法从界面上看出是哪条赢了。取第一条至少可预测，想知道后一条为
什么没生效，把它往前拖就行。

条件是一棵用 `logic` 串起来的平坦列表，运算优先级 NOT > AND > OR：逐个累加
`group`，遇到非 AND 就折进 `result` 再开新组。不引入嵌套结构是因为界面上
本来就是"一行一个条件，右边选 and/or"的表单，平坦列表正好一一对应。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

from airss.store.db import Database

log = logging.getLogger(__name__)

# 字段分三类：文本按 contains/exact/regex 比，布尔按 exact 比 true/false，
# 日期只接受 before/after。分开校验是为了在保存时就把"给标题配一个 after
# 操作符"这种错误挡住，而不是等第一篇文章入库时静默不匹配。
TEXT_FIELDS = (
    "feed_name",
    "feed_category",
    "article_title",
    "article_content",
    "article_summary",
    "author",
    "url",
    "article_tags",
)
BOOL_FIELDS = ("is_read", "is_favorite", "is_hidden", "is_read_later")
DATE_FIELDS = ("published_at",)
FIELDS = TEXT_FIELDS + BOOL_FIELDS + DATE_FIELDS

TEXT_OPERATORS = ("contains", "exact", "regex")
DATE_OPERATORS = ("before", "after")

ACTIONS = (
    "favorite",
    "unfavorite",
    "hide",
    "unhide",
    "mark_read",
    "mark_unread",
    "read_later",
    "remove_read_later",
)

# 动作 → 状态列与取值。一个规则里同一列出现两次时后写的生效（按用户书写的
# 顺序覆盖），这样"先收藏再取消收藏"这种奇怪组合至少是可解释的。
_ACTION_STATE: dict[str, tuple[str, bool]] = {
    "favorite": ("is_favorite", True),
    "unfavorite": ("is_favorite", False),
    "hide": ("is_hidden", True),
    "unhide": ("is_hidden", False),
    "mark_read": ("is_read", True),
    "mark_unread": ("is_read", False),
    "read_later": ("is_read_later", True),
    "remove_read_later": ("is_read_later", False),
}

MAX_NAME_LENGTH = 120
MAX_CONDITIONS = 20
MAX_VALUES = 20
MAX_VALUE_LENGTH = 500
MAX_PATTERN_LENGTH = 200

# 正文条件匹配前要剥标签：RSS 的 content:encoded 只写了 html，没有 text。
_TAG_STRIP = re.compile(r"<[^>]+>")


class RuleError(ValueError):
    """规则内容不合法。消息是给用户看的中文。"""


@dataclass(frozen=True)
class Rule:
    id: int
    user_id: int
    name: str
    enabled: bool
    position: int
    conditions: list[dict[str, Any]]
    actions: list[str]
    created_at: str
    updated_at: str


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def _normalize_values(raw: dict[str, Any]) -> list[str]:
    """把 value / values 统一成一个字符串列表。

    MrRSS 允许两种写法，是为了让前端在单选和多选控件之间切换时不用改结构。
    """
    values: list[str] = []
    single = raw.get("value")
    if isinstance(single, str) and single != "":
        values.append(single)
    multi = raw.get("values")
    if isinstance(multi, list):
        for item in multi:
            if isinstance(item, str) and item != "":
                values.append(item)
            elif isinstance(item, (int, float)):
                values.append(str(item))
    return values


def normalize_conditions(raw: Any) -> list[dict[str, Any]]:
    """校验并规范化条件列表。抛 RuleError。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise RuleError("conditions 必须是数组")
    if len(raw) > MAX_CONDITIONS:
        raise RuleError(f"条件最多 {MAX_CONDITIONS} 个")

    result: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise RuleError(f"第 {index} 个条件不是对象")
        field = item.get("field")
        if field not in FIELDS:
            raise RuleError(f"第 {index} 个条件的字段不支持：{field!r}")
        operator = item.get("operator") or "contains"
        if field in DATE_FIELDS:
            if operator not in DATE_OPERATORS:
                raise RuleError(f"日期条件只支持 {'/'.join(DATE_OPERATORS)}")
        elif field in BOOL_FIELDS:
            operator = "exact"
        elif operator not in TEXT_OPERATORS:
            raise RuleError(f"文本条件只支持 {'/'.join(TEXT_OPERATORS)}")

        logic = item.get("logic") or "and"
        if logic not in ("and", "or"):
            raise RuleError(f"logic 只能是 and 或 or，收到 {logic!r}")

        values = _normalize_values(item)
        for value in values:
            if len(value) > MAX_VALUE_LENGTH:
                raise RuleError(f"条件值最长 {MAX_VALUE_LENGTH} 个字符")
        if len(values) > MAX_VALUES:
            raise RuleError(f"单个条件最多 {MAX_VALUES} 个候选值")

        if field in BOOL_FIELDS:
            # 布尔条件的"值"其实是期望的当前状态。允许空值表示"字段为真"，
            # 这样界面上勾一个"已收藏"就够了，不必再填 true。
            if not values:
                values = ["true"]
            for value in values:
                if value.strip().lower() not in ("true", "false", "1", "0"):
                    raise RuleError("布尔条件的值只能是 true / false")
        elif not values:
            # 空值的文本条件在 MrRSS 里恒真（相当于禁用该行）。保留这个语义，
            # 但明确记录成 empty，求值时不必再猜。
            pass

        if operator == "regex":
            for value in values:
                if len(value) > MAX_PATTERN_LENGTH:
                    raise RuleError(f"正则最长 {MAX_PATTERN_LENGTH} 个字符")
                try:
                    _compile(value)
                except re.error as exc:
                    raise RuleError(f"正则不合法：{value!r}（{exc}）") from exc

        result.append(
            {
                "field": field,
                "operator": operator,
                "logic": logic,
                "negate": bool(item.get("negate", False)),
                "values": values,
            }
        )
    return result


def normalize_actions(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not raw:
        raise RuleError("actions 必须是非空数组")
    seen: list[str] = []
    for item in raw:
        if not isinstance(item, str) or item not in ACTIONS:
            raise RuleError(f"不支持的动作：{item!r}")
        if item not in seen:
            seen.append(item)
    if not seen:
        raise RuleError("actions 必须是非空数组")
    return seen


def normalize_name(raw: Any) -> str:
    name = str(raw or "").strip()
    if not name:
        raise RuleError("规则名称不能为空")
    if len(name) > MAX_NAME_LENGTH:
        raise RuleError(f"规则名称最长 {MAX_NAME_LENGTH} 个字符")
    return name


# ---------------------------------------------------------------------------
# 求值
# ---------------------------------------------------------------------------


def _text_of(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(str(item) for item in value)
    return str(value)


def _match_text(operator: str, haystack: str, values: list[str]) -> bool:
    if not values:
        # 空条件视为真：用户在界面上加了一行但没填值，不该把文章全过滤掉。
        return True
    lowered = haystack.lower()
    for value in values:
        needle = value.lower()
        if operator == "contains":
            if needle in lowered:
                return True
        elif operator == "exact":
            if lowered == needle:
                return True
        elif operator == "regex":
            try:
                if _compile(value).search(haystack):
                    return True
            except re.error:  # 保存时校验过；运行期仍可能因版本差异失败
                continue
    return False


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[: len(fmt) + 2], fmt)
        except ValueError:
            continue
    return None


def _match_date(operator: str, published: Any, values: list[str]) -> bool:
    if not values:
        return True
    left = _parse_dt(published)
    if left is None:
        return False
    for value in values:
        right = _parse_dt(value)
        if right is None:
            continue
        # 把两侧拉到同一时区基准再比较。文章时间来自 feed，规则值是用户手填的，
        # 两边带不带时区都可能——直接比会抛 "can't compare offset-naive and
        # offset-aware datetimes"，所以缺时区的一方按另一边对齐（都当 UTC 理解）。
        if left.tzinfo is None and right.tzinfo is not None:
            left_cmp = left.replace(tzinfo=right.tzinfo)
        elif left.tzinfo is not None and right.tzinfo is None:
            right = right.replace(tzinfo=left.tzinfo)
            left_cmp = left
        else:
            left_cmp = left
        if operator == "before" and left_cmp < right:
            return True
        if operator == "after" and left_cmp > right:
            return True
    return False


def _match_one(condition: dict[str, Any], context: dict[str, Any]) -> bool:
    field = condition["field"]
    operator = condition["operator"]
    values = condition.get("values") or []

    if field in BOOL_FIELDS:
        actual = bool(context.get(field, False))
        wanted = {
            value.strip().lower() in ("true", "1") for value in values
        }
        matched = actual in wanted or (not values and actual)
    elif field in DATE_FIELDS:
        matched = _match_date(operator, context.get(field), values)
    else:
        matched = _match_text(operator, _text_of(context.get(field)), values)

    return not matched if condition.get("negate") else matched


def matches(conditions: list[dict[str, Any]], context: dict[str, Any]) -> bool:
    """按 NOT > AND > OR 的优先级求值。空条件恒真。"""
    if not conditions:
        return True
    result = False
    group = True
    first = True
    for condition in conditions:
        value = _match_one(condition, context)
        if first:
            group = value
            first = False
        elif condition.get("logic") == "and":
            group = group and value
        else:
            result = result or group
            group = value
    return result or group


def _changes_for(rule: Rule) -> dict[str, bool]:
    changes: dict[str, bool] = {}
    for action in rule.actions:
        column, value = _ACTION_STATE[action]
        changes[column] = value
    return changes


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------


def _row_to_rule(row: sqlite3.Row) -> Rule:
    try:
        conditions = json.loads(row["conditions"] or "[]")
    except json.JSONDecodeError:
        log.warning("规则 %s 的条件不是合法 JSON，按空条件处理", row["id"])
        conditions = []
    try:
        actions = json.loads(row["actions"] or "[]")
    except json.JSONDecodeError:
        log.warning("规则 %s 的动作不是合法 JSON，按空动作处理", row["id"])
        actions = []
    return Rule(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        name=str(row["name"]),
        enabled=bool(row["enabled"]),
        position=int(row["position"]),
        conditions=conditions,
        actions=actions,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


_RULE_COLUMNS = (
    "id, user_id, name, enabled, position, conditions, actions, created_at, updated_at"
)


async def list_rules(db: Database, user_id: int) -> list[Rule]:
    rows = await db.fetch_all(
        f"SELECT {_RULE_COLUMNS} FROM rules WHERE user_id = ? ORDER BY position, id",
        (user_id,),
    )
    return [_row_to_rule(row) for row in rows]


async def get_rule(db: Database, *, user_id: int, rule_id: int) -> Rule | None:
    row = await db.fetch_one(
        f"SELECT {_RULE_COLUMNS} FROM rules WHERE user_id = ? AND id = ?",
        (user_id, rule_id),
    )
    return _row_to_rule(row) if row else None


def _create_rule_sync(
    conn: sqlite3.Connection,
    user_id: int,
    name: str,
    enabled: bool,
    conditions: list[dict[str, Any]],
    actions: list[str],
    now_iso: str,
) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS next FROM rules WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    position = int(row["next"]) if row else 0
    cursor = conn.execute(
        """
        INSERT INTO rules
            (user_id, name, enabled, position, conditions, actions, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            name,
            1 if enabled else 0,
            position,
            json.dumps(conditions, ensure_ascii=False),
            json.dumps(actions, ensure_ascii=False),
            now_iso,
            now_iso,
        ),
    )
    return int(cursor.lastrowid or 0)


async def create_rule(
    db: Database,
    *,
    user_id: int,
    name: str,
    conditions: Any,
    actions: Any,
    enabled: bool = True,
    now_iso: str,
) -> Rule:
    clean_name = normalize_name(name)
    clean_conditions = normalize_conditions(conditions)
    clean_actions = normalize_actions(actions)
    rule_id = int(
        await db.run_write(
            _create_rule_sync,
            user_id,
            clean_name,
            enabled,
            clean_conditions,
            clean_actions,
            now_iso,
        )
    )
    rule = await get_rule(db, user_id=user_id, rule_id=rule_id)
    if rule is None:  # pragma: no cover - 同事务内刚写入
        raise RuleError("规则创建失败")
    return rule


def _update_rule_sync(
    conn: sqlite3.Connection,
    user_id: int,
    rule_id: int,
    fields: dict[str, Any],
    now_iso: str,
) -> bool:
    if not fields:
        return True
    assignments = ", ".join(f"{name} = ?" for name in fields)
    params = list(fields.values())
    cursor = conn.execute(
        f"UPDATE rules SET {assignments}, updated_at = ? WHERE user_id = ? AND id = ?",
        (*params, now_iso, user_id, rule_id),
    )
    return cursor.rowcount > 0


async def update_rule(
    db: Database,
    *,
    user_id: int,
    rule_id: int,
    now_iso: str,
    name: str | None = None,
    enabled: bool | None = None,
    conditions: Any | None = None,
    actions: Any | None = None,
    position: int | None = None,
) -> Rule | None:
    fields: dict[str, Any] = {}
    if name is not None:
        fields["name"] = normalize_name(name)
    if enabled is not None:
        fields["enabled"] = 1 if enabled else 0
    if conditions is not None:
        fields["conditions"] = json.dumps(
            normalize_conditions(conditions), ensure_ascii=False
        )
    if actions is not None:
        fields["actions"] = json.dumps(normalize_actions(actions), ensure_ascii=False)
    if position is not None:
        fields["position"] = int(position)

    if fields:
        ok = await db.run_write(_update_rule_sync, user_id, rule_id, fields, now_iso)
        if not ok:
            return None
    return await get_rule(db, user_id=user_id, rule_id=rule_id)


def _delete_rule_sync(conn: sqlite3.Connection, user_id: int, rule_id: int) -> bool:
    cursor = conn.execute(
        "DELETE FROM rules WHERE user_id = ? AND id = ?", (user_id, rule_id)
    )
    return cursor.rowcount > 0


async def delete_rule(db: Database, *, user_id: int, rule_id: int) -> bool:
    return bool(await db.run_write(_delete_rule_sync, user_id, rule_id))


async def reorder(db: Database, *, user_id: int, rule_ids: list[int], now_iso: str) -> None:
    """按给定的顺序重排。

    要求传入的 id 集合与当前规则集合完全一致：少传的规则会保留旧 position，
    与新分配的 position 撞在一起，排序就成了不确定的结果，界面上看起来像是
    "拖完自己跳回去"。多半是客户端拿的是过期列表，让它刷新重来更好。
    """
    owned = {rule.id for rule in await list_rules(db, user_id)}
    if len(rule_ids) != len(owned) or set(rule_ids) != owned:
        raise RuleError("规则列表已变化，请刷新后重试")

    def _sync(conn: sqlite3.Connection) -> None:
        conn.executemany(
            "UPDATE rules SET position = ?, updated_at = ? WHERE user_id = ? AND id = ?",
            [(index, now_iso, user_id, rule_id) for index, rule_id in enumerate(rule_ids)],
        )

    await db.run_write(_sync)


# ---------------------------------------------------------------------------
# 应用
# ---------------------------------------------------------------------------


def _load_contexts_sync(
    conn: sqlite3.Connection, user_id: int, article_ids: list[int]
) -> dict[int, dict[str, Any]]:
    if not article_ids:
        return {}
    placeholders = ",".join("?" * len(article_ids))
    rows = conn.execute(
        f"""
        SELECT a.id AS id, a.title AS title, a.url AS url, a.author AS author,
               a.summary AS summary, a.published_at AS published_at,
               COALESCE(s.custom_title, f.title) AS feed_name,
               COALESCE(s.category, '') AS feed_category,
               COALESCE(st.is_read, 0) AS is_read,
               COALESCE(st.is_favorite, 0) AS is_favorite,
               COALESCE(st.is_hidden, 0) AS is_hidden,
               COALESCE(st.is_read_later, 0) AS is_read_later
          FROM articles a
          JOIN feeds f ON f.id = a.feed_id
          LEFT JOIN subscriptions s ON s.feed_id = a.feed_id AND s.user_id = ?
          LEFT JOIN user_article_state st ON st.article_id = a.id AND st.user_id = ?
         WHERE a.id IN ({placeholders})
        """,
        (user_id, user_id, *article_ids),
    ).fetchall()

    contexts: dict[int, dict[str, Any]] = {}
    for row in rows:
        contexts[int(row["id"])] = {
            "feed_name": row["feed_name"] or "",
            "feed_category": row["feed_category"] or "",
            "article_title": row["title"] or "",
            "article_summary": row["summary"] or "",
            "author": row["author"] or "",
            "url": row["url"] or "",
            "published_at": row["published_at"],
            "is_read": bool(row["is_read"]),
            "is_favorite": bool(row["is_favorite"]),
            "is_hidden": bool(row["is_hidden"]),
            "is_read_later": bool(row["is_read_later"]),
        }
    return contexts


def _needs_content(rules: list[Rule]) -> bool:
    return any(
        condition["field"] == "article_content"
        for rule in rules
        for condition in rule.conditions
    )


def _needs_tags(rules: list[Rule]) -> bool:
    return any(
        condition["field"] == "article_tags"
        for rule in rules
        for condition in rule.conditions
    )


def _attach_content_sync(
    conn: sqlite3.Connection, contexts: dict[int, dict[str, Any]]
) -> None:
    """补正文供 article_content 条件使用。

    正文在库里可能只有 html 没有 text：RSS 自带的 content:encoded 走
    `_save_entries_sync` 只写 html，不跑抽取。这种行要先把标签剥掉再匹配，
    否则关键词被标签切开（`<p>量子</p><p>计算</p>`）就永远命中不了。
    """
    if not contexts:
        return
    ids = list(contexts)
    placeholders = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT article_id, text, html FROM article_contents "
        f"WHERE article_id IN ({placeholders})",
        tuple(ids),
    ).fetchall()
    for row in rows:
        context = contexts.get(int(row["article_id"]))
        if context is None:
            continue
        text = row["text"]
        if not text and row["html"]:
            text = _TAG_STRIP.sub(" ", str(row["html"]))
        context["article_content"] = text or ""


def _attach_tags_sync(
    conn: sqlite3.Connection, contexts: dict[int, dict[str, Any]]
) -> None:
    if not contexts:
        return
    ids = list(contexts)
    placeholders = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT article_id, tag FROM article_tags WHERE article_id IN ({placeholders})",
        tuple(ids),
    ).fetchall()
    for row in rows:
        context = contexts.get(int(row["article_id"]))
        if context is not None:
            context.setdefault("article_tags", []).append(str(row["tag"]))
    for context in contexts.values():
        context.setdefault("article_tags", [])


def _enabled_rules_sync(conn: sqlite3.Connection, user_id: int) -> list[Rule]:
    rows = conn.execute(
        f"SELECT {_RULE_COLUMNS} FROM rules "
        "WHERE user_id = ? AND enabled = 1 ORDER BY position, id",
        (user_id,),
    ).fetchall()
    return [_row_to_rule(row) for row in rows]


def _decide(
    rules: list[Rule], contexts: dict[int, dict[str, Any]]
) -> dict[int, dict[str, bool]]:
    """对每篇文章找出第一条命中的规则，返回 article_id → 状态变更。"""
    decided: dict[int, dict[str, bool]] = {}
    for article_id, context in contexts.items():
        for rule in rules:
            if matches(rule.conditions, context):
                changes = _changes_for(rule)
                if changes:
                    decided[article_id] = changes
                break
    return decided


def _write_states_sync(
    conn: sqlite3.Connection,
    user_id: int,
    decided: dict[int, dict[str, bool]],
    now_iso: str,
) -> int:
    """写状态并同步调整未读数。返回被改过状态的文章数。

    这里没有复用 `state._upsert_state_sync`，因为它只按 is_read 的翻转调
    未读数，而规则还常做 hide。未读数的口径是"既没读也没隐藏"
    （见 `state._recompute_unread_sync`），所以按前后口径差算一次 delta
    更准确：先算这篇文章在规则前/后算不算未读，再一次性加减。
    """
    if not decided:
        return 0

    from airss.reader.state import STATE_COLUMNS

    applied = 0
    for article_id, changes in decided.items():
        unknown = set(changes) - set(STATE_COLUMNS)
        if unknown:
            raise ValueError(f"未知的状态字段：{sorted(unknown)}")

        before = conn.execute(
            "SELECT is_read, is_hidden FROM user_article_state "
            "WHERE user_id = ? AND article_id = ?",
            (user_id, article_id),
        ).fetchone()
        was_read = bool(before["is_read"]) if before else False
        was_hidden = bool(before["is_hidden"]) if before else False

        columns = list(changes)
        assignments = ", ".join(f"{col} = excluded.{col}" for col in columns)
        values = [1 if changes[col] else 0 for col in columns]
        conn.execute(
            f"""
            INSERT INTO user_article_state (user_id, article_id, {", ".join(columns)}, updated_at)
            VALUES (?, ?, {", ".join("?" * len(columns))}, ?)
            ON CONFLICT(user_id, article_id) DO UPDATE SET
                {assignments},
                updated_at = excluded.updated_at
            """,
            (user_id, article_id, *values, now_iso),
        )

        now_read = changes.get("is_read", was_read)
        now_hidden = changes.get("is_hidden", was_hidden)
        was_unread = not (was_read or was_hidden)
        now_unread = not (now_read or now_hidden)
        delta = int(now_unread) - int(was_unread)
        if delta:
            conn.execute(
                "UPDATE subscriptions SET unread_count = MAX(0, unread_count + ?) "
                "WHERE user_id = ? AND feed_id = (SELECT feed_id FROM articles WHERE id = ?)",
                (delta, user_id, article_id),
            )
        applied += 1
    return applied


def apply_new_articles_sync(
    conn: sqlite3.Connection,
    feed_id: int,
    article_ids: list[int],
    now_iso: str,
) -> int:
    """入库后给每个订阅者跑一遍他自己的规则。返回被改过状态的文章数（跨用户累加）。

    在抓取事务内调用。规则求值只读 articles / article_contents / article_tags，
    写 user_article_state，与入库共用一把写锁——避免"文章已可见但规则还没跑"
    的中间态被前端轮询抓到。
    """
    if not article_ids:
        return 0
    subscribers = [
        int(row["user_id"])
        for row in conn.execute(
            "SELECT user_id FROM subscriptions WHERE feed_id = ?", (feed_id,)
        ).fetchall()
    ]
    if not subscribers:
        return 0

    total = 0
    for user_id in subscribers:
        rules = _enabled_rules_sync(conn, user_id)
        if not rules:
            continue
        contexts = _load_contexts_sync(conn, user_id, article_ids)
        if not contexts:
            continue
        if _needs_content(rules):
            _attach_content_sync(conn, contexts)
        if _needs_tags(rules):
            _attach_tags_sync(conn, contexts)
        decided = _decide(rules, contexts)
        total += _write_states_sync(conn, user_id, decided, now_iso)
    return total


def _apply_rule_to_history_sync(
    conn: sqlite3.Connection,
    user_id: int,
    rule: Rule,
    now_iso: str,
    limit: int,
) -> int:
    rows = conn.execute(
        """
        SELECT a.id AS id FROM articles a
          JOIN subscriptions s ON s.feed_id = a.feed_id AND s.user_id = ?
         ORDER BY a.published_at DESC, a.id DESC
         LIMIT ?
        """,
        (user_id, limit),
    ).fetchall()
    ids = [int(row["id"]) for row in rows]
    if not ids:
        return 0
    contexts = _load_contexts_sync(conn, user_id, ids)
    if rule.conditions and _needs_content([rule]):
        _attach_content_sync(conn, contexts)
    if rule.conditions and _needs_tags([rule]):
        _attach_tags_sync(conn, contexts)

    decided = {
        article_id: changes
        for article_id, context in contexts.items()
        if matches(rule.conditions, context)
        for changes in [_changes_for(rule)]
        if changes
    }
    return _write_states_sync(conn, user_id, decided, now_iso)


async def apply_rule_to_history(
    db: Database,
    *,
    user_id: int,
    rule: Rule,
    now_iso: str,
    limit: int = 2000,
) -> int:
    """把一条规则补应用到该用户已有的文章上。

    新建规则时默认不回溯（否则一次误操作会把几千篇标成已读），由调用方显式
    传 apply_to_existing。上限 2000 篇是为了让写锁持有时间可控——再老的
    文章，用户翻到的概率已经很低了。
    """
    return int(
        await db.run_write(
            _apply_rule_to_history_sync, user_id, rule, now_iso, int(limit)
        )
    )
