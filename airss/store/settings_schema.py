"""设置项的单一事实来源。

为什么需要它：key、类型、默认值原本散在五个模块里，同一个布尔值有人写
`"true"/"false"`、有人写 `"1"/"0"`，读的时候各写一套解析。加一项新设置
要同时改常量、解析和前端表单，漏一处就是"开关存进去了但没生效"。

两类东西刻意不登记：
- **运行状态**（`cleanup.last_run_at`、`cleanup.last_report`、
  `article_revision`）：这是数据不是配置，不该出现在设置表单里，
  更不该被 `PUT /api/settings` 覆盖掉。
- **结构化配置**（`ai_config`）：内部有跨字段约束、部分字段要加密，
  自己管一段 JSON 更清楚；这里只登记成一个只读项，让"这个 key 是
  干什么的"有据可查。

布尔值统一写成 `"true"` / `"false"`。读取方向保留对 `"1"` / `"0"` 的
兼容，因为老库里的确有这两种写法混着；写入方向只产出统一格式。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from airss.store.clock import to_iso
from airss.store.db import Database
from airss.store.settings import get_many, set_value

__all__ = [
    "BY_KEY",
    "CATEGORY_GENERAL",
    "CATEGORY_INTEGRATION",
    "CATEGORY_SEARCH",
    "CATEGORY_SECURITY",
    "CATEGORY_STORAGE",
    "KIND_BOOL",
    "KIND_FLOAT",
    "KIND_INT",
    "KIND_JSON",
    "KIND_STR",
    "SETTINGS",
    "SettingError",
    "SettingSpec",
    "read",
    "read_one",
    "snapshot",
    "spec",
    "write",
]

KIND_BOOL = "bool"
KIND_INT = "int"
KIND_FLOAT = "float"
KIND_STR = "str"
KIND_JSON = "json"

CATEGORY_GENERAL = "general"
CATEGORY_SEARCH = "search"
CATEGORY_STORAGE = "storage"
CATEGORY_INTEGRATION = "integration"
CATEGORY_SECURITY = "security"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off", ""})


class SettingError(ValueError):
    """值不合规。消息可直接展示给用户。"""


@dataclass(frozen=True)
class SettingSpec:
    key: str
    kind: str
    default: Any
    label: str
    description: str = ""
    category: str = CATEGORY_GENERAL
    minimum: float | None = None
    maximum: float | None = None
    read_only: bool = False
    dedicated_ui: bool = False
    """已有专属界面（带预估/预览等更合适的交互）。通用设置表会跳过它，
    避免同一个开关在两个地方各渲染一遍、彼此看着不一致。"""

    # ---- 读：宽松 ----
    def coerce(self, raw: str | None) -> Any:
        """把库里的字符串还原成 Python 值。

        解析失败一律回落默认值而不是抛错：一条脏数据不该让整个设置页打不开。
        """
        if raw is None:
            return self.default
        if self.kind == KIND_BOOL:
            text = raw.strip().lower()
            if text in _TRUE:
                return True
            if text in _FALSE:
                return False
            return self.default
        if self.kind in (KIND_INT, KIND_FLOAT):
            try:
                value = int(raw) if self.kind == KIND_INT else float(raw)
            except (TypeError, ValueError):
                return self.default
            return self._clamp(value)
        if self.kind == KIND_JSON:
            try:
                return json.loads(raw)
            except (TypeError, ValueError):
                return self.default
        return raw

    def _clamp(self, value: float) -> Any:
        if self.minimum is not None and value < self.minimum:
            value = self.minimum
        if self.maximum is not None and value > self.maximum:
            value = self.maximum
        return int(value) if self.kind == KIND_INT else float(value)

    # ---- 写：严格 ----
    def validate(self, value: Any) -> Any:
        """校验并规范化一个待写入的值。不合规抛 SettingError。"""
        if self.read_only:
            raise SettingError(f"设置项 {self.key} 不可修改")
        if self.kind == KIND_BOOL:
            if not isinstance(value, bool):
                raise SettingError(f"{self.label} 只接受布尔值")
            return value
        if self.kind in (KIND_INT, KIND_FLOAT):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise SettingError(f"{self.label} 只接受数字")
            if self.minimum is not None and value < self.minimum:
                raise SettingError(f"{self.label} 不能小于 {self.minimum:g}")
            if self.maximum is not None and value > self.maximum:
                raise SettingError(f"{self.label} 不能大于 {self.maximum:g}")
            return int(value) if self.kind == KIND_INT else float(value)
        if self.kind == KIND_JSON:
            json.dumps(value)  # 只为确认可序列化
            return value
        if not isinstance(value, str):
            raise SettingError(f"{self.label} 只接受字符串")
        return value

    def encode(self, value: Any) -> str:
        if self.kind == KIND_BOOL:
            return "true" if value else "false"
        if self.kind == KIND_JSON:
            return json.dumps(value, ensure_ascii=False)
        if self.kind == KIND_INT:
            return str(int(value))
        if self.kind == KIND_FLOAT:
            return repr(float(value))
        return str(value)

    def to_meta(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "default": self.default,
            "label": self.label,
            "description": self.description,
            "category": self.category,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "read_only": self.read_only,
            "dedicated_ui": self.dedicated_ui,
        }


# ---------------------------------------------------------------- 注册表
#
# 新增设置项时只改这里，然后让业务模块从这里取 key 与默认值，
# 不要再各自写一份常量。

REGISTRATION_OPEN = SettingSpec(
    key="registration_open",
    kind=KIND_BOOL,
    default=True,
    label="开放注册",
    description="关闭后只有管理员能添加用户。首个用户始终可以注册。",
    category=CATEGORY_GENERAL,
    dedicated_ui=True,
)

EVENT_GROUPING_ENABLED = SettingSpec(
    key="event_grouping_enabled",
    kind=KIND_BOOL,
    default=True,
    label="跨源事件聚合",
    description="把报道同一事件的多篇文章合并成一条，展开看各方措辞。",
    category=CATEGORY_SEARCH,
)

EVENT_SIMILARITY_THRESHOLD = SettingSpec(
    key="event_similarity_threshold",
    kind=KIND_FLOAT,
    default=0.80,
    label="事件聚合阈值",
    description="向量相似度高于此值才归为一组。0 表示关闭聚合；调低会合并更多，也更容易错聚合。",
    category=CATEGORY_SEARCH,
    minimum=0.0,
    maximum=0.99,
)

CLEANUP_ENABLED = SettingSpec(
    key="cleanup.enabled",
    kind=KIND_BOOL,
    default=False,
    label="自动清理",
    description="按保留期定期删除可重抓的正文缓存与过期文章。收藏与知识库文章永不删除。",
    category=CATEGORY_STORAGE,
    dedicated_ui=True,
)

CLEANUP_CONTENT_DAYS = SettingSpec(
    key="cleanup.content_retention_days",
    kind=KIND_INT,
    default=30,
    label="正文缓存保留天数",
    description="只清理补抓来的正文；订阅源自己提供的全文永久保留。0 表示不清理。",
    category=CATEGORY_STORAGE,
    minimum=0,
    maximum=3650,
    dedicated_ui=True,
)

CLEANUP_ARTICLE_DAYS = SettingSpec(
    key="cleanup.article_retention_days",
    kind=KIND_INT,
    default=0,
    label="文章保留天数",
    description="超期文章连标题一起删除。0 表示从不删除文章。",
    category=CATEGORY_STORAGE,
    minimum=0,
    maximum=3650,
    dedicated_ui=True,
)

MEDIA_ENABLED = SettingSpec(
    key="media_cache.enabled",
    kind=KIND_BOOL,
    default=False,
    label="图片缓存代理",
    description="由服务端代为抓取正文图片并落盘，绕过防盗链，原文下线后仍可显示。",
    category=CATEGORY_STORAGE,
    dedicated_ui=True,
)

MEDIA_MAX_SIZE_MB = SettingSpec(
    key="media_cache.max_size_mb",
    kind=KIND_INT,
    default=200,
    label="图片缓存容量上限",
    description="超过后按最旧优先回收。单位 MB。",
    category=CATEGORY_STORAGE,
    minimum=16,
    maximum=4096,
    dedicated_ui=True,
)

MEDIA_MAX_AGE_DAYS = SettingSpec(
    key="media_cache.max_age_days",
    kind=KIND_INT,
    default=7,
    label="图片缓存保留天数",
    description="超过后重新抓取一次，源站换了图能跟上。",
    category=CATEGORY_STORAGE,
    minimum=1,
    maximum=365,
    dedicated_ui=True,
)

FULLTEXT_BACKFILL = SettingSpec(
    key="fetch.auto_backfill_fulltext",
    kind=KIND_BOOL,
    default=True,
    label="后台补齐正文",
    description=(
        "订阅源只给摘要时，入库后在后台逐篇抓取原文补全，打开文章时正文已在本地。"
        "关闭后改为点开时才抓。"
    ),
    category=CATEGORY_STORAGE,
)

ALLOW_PRIVATE_NETWORKS = SettingSpec(
    key="fetch.allow_private_networks",
    kind=KIND_BOOL,
    default=False,
    label="允许订阅内网与自建源",
    description=(
        "开启后可以填写 192.168.x.x、10.x.x.x 这类内网地址，"
        "以及 1200、3000 这类非标准端口——自建 RSSHub、Miniflux 都需要它。"
        "代价是服务端从此能请求你的内网，只在自己人用这个实例时才开。"
    ),
    category=CATEGORY_SECURITY,
)

AI_CONFIG = SettingSpec(
    key="ai_config",
    kind=KIND_JSON,
    default=None,
    label="AI 配置",
    description="服务商、模型分配与加密后的密钥。由 AI 配置端点自行管理。",
    category=CATEGORY_INTEGRATION,
    read_only=True,
    dedicated_ui=True,
)

SETTINGS: tuple[SettingSpec, ...] = (
    REGISTRATION_OPEN,
    EVENT_GROUPING_ENABLED,
    EVENT_SIMILARITY_THRESHOLD,
    CLEANUP_ENABLED,
    CLEANUP_CONTENT_DAYS,
    CLEANUP_ARTICLE_DAYS,
    MEDIA_ENABLED,
    MEDIA_MAX_SIZE_MB,
    MEDIA_MAX_AGE_DAYS,
    FULLTEXT_BACKFILL,
    ALLOW_PRIVATE_NETWORKS,
    AI_CONFIG,
)

BY_KEY: dict[str, SettingSpec] = {item.key: item for item in SETTINGS}


def spec(key: str) -> SettingSpec:
    try:
        return BY_KEY[key]
    except KeyError:
        raise SettingError(f"未知设置项 {key}") from None


async def read(db: Database) -> dict[str, Any]:
    """读出所有已登记设置项的当前值，解析成 Python 类型。"""
    rows = await get_many(db, list(BY_KEY))
    return {key: item.coerce(rows.get(key)) for key, item in BY_KEY.items()}


async def read_one(db: Database, key: str) -> Any:
    item = spec(key)
    rows = await get_many(db, [key])
    return item.coerce(rows.get(key))


async def write(
    db: Database, patch: dict[str, Any], *, now_iso: str | None = None
) -> dict[str, Any]:
    """按 key 写入一批值。全部校验通过后才落库，避免写一半失败留下半套配置。

    未知 key 直接报错而不是静默忽略：拼错一个 key 却返回成功，
    用户会以为设置生效了。
    """
    if not patch:
        return {}
    prepared: list[tuple[str, str]] = []
    for key, value in patch.items():
        item = spec(key)
        if value is None:
            continue
        prepared.append((key, item.encode(item.validate(value))))
    if not prepared:
        return {}
    stamp = now_iso or to_iso(datetime.now(timezone.utc))
    for key, encoded in prepared:
        await set_value(db, key, encoded)
    return {key: spec(key).coerce(encoded) for key, encoded in prepared}


async def snapshot(db: Database) -> dict[str, Any]:
    """给设置页用的快照：元信息 + 当前值，只读项不返回值。"""
    current = await read(db)
    items = []
    for item in SETTINGS:
        entry = item.to_meta()
        # 只读项（ai_config）的值里可能有加密串，不回传
        entry["value"] = None if item.read_only else current[item.key]
        items.append(entry)
    return {"settings": items}
