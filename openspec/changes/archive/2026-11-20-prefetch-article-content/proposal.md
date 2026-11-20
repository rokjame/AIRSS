# Proposal

## Why

打开同一篇文章时正文每次都要重新加载：前端没有任何正文缓存，`ReadingView.open()` 在打开瞬间就 `content.value = null` 并显示骨架屏（`frontend/src/views/ReadingView.vue:262`），即使打开的正是当前这篇。更关键的是缓存层与抓取层混在一起——`GET /api/articles/{id}/content` 无法只读本地，遇到 `source='excerpt'` 或根本没有正文行时会顺路去抓站外网页（`airss/api/article_routes.py:327-328` 的 `needs_full_text(stored)` 对这些行返回 True）。实测列表前 20 条里有 8 条完全没有正文行，另有一批 `excerpt`，因此「点开一篇没读过的文章」实际是一次几百毫秒到几秒的外站请求。当前库内 297 篇文章中 104 篇连正文行都没有，这个体验缺口会随订阅源增长继续放大。

## What Changes

- **正文接口新增本地只读模式**：`GET /api/articles/{id}/content` 增加 `local_only` 参数。为真时只返回库内已有正文，绝不发起外站请求，也不写入失败记录。
- **新增前端正文缓存**：模块级 LRU（按 article id 索引，容量 40 条），打开文章、手动重新抓取、预取三条路径共用，命中时直接渲染，不再显示骨架屏。
- **新增列表空闲预取**：列表加载完一页后，在浏览器空闲时通过 `local_only` 批量取前 5 条正文写入缓存。因为不抓外站，这层可以无条件执行。
- **新增悬停预取**：桌面端鼠标在列表行停留 150ms 后，对该篇执行完整抓取并写入缓存；移开即取消。这一层是唯一会替用户访问外站的自动行为，因此只由明确的鼠标意图触发，并受「同时最多 2 个在途、超过 5 秒放弃」的节流约束。
- **打开链路去串行化**：`markRead` 不再阻塞正文请求，缓存命中时正文与已读标记并行完成。

## Capabilities

### New Capabilities
- `reading/article-content-delivery`: 正文从请求到渲染的交付方式，包括本地只读取数、客户端缓存、基于意图的预取，以及缓存与外部抓取的边界划分。

### Modified Capabilities
<!-- 本项目暂无已归档的主规范文件（openspec/specs 仅有 .gitkeep） -->

## Impact

- **后端**：`airss/api/article_routes.py` 的 `get_article_content` 增加一个布尔查询参数与一条分支判断；不改变现有调用方行为（默认 `local_only=False`）。
- **前端**：新增 `frontend/src/utils/contentCache.ts`；修改 `frontend/src/views/ReadingView.vue`（`open()` 与 `handleFetchFullContent`）、`frontend/src/components/ArticleList.vue`（行级 hover 事件）、`frontend/src/api.ts`（`articleContent` 增加 `localOnly` 选项）。
- **API**：`/api/articles/{id}/content` 新增可选 query 参数，向后兼容。
- **依赖**：无新增外部依赖，缓存与节流均用现有运行时能力实现。
