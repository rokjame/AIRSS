# Design

## Context

见 `proposal.md` 的 Why 一节。设计需要在此基础上补充两组实测事实。

**正文接口的两种代价差异极大。** 库内已有正文时，`get_article_content` 走 `airss/feed/content.py:734` 的 `get_content`，做一次 SQLite 点查加一次消毒，实测 3.10~4.41ms/篇（最大 8 篇样本，正文 37KB~48KB）；无正文时走 `fetch_full_content`，是真实外站 HTTP 请求，几百毫秒到几秒。当前这两条路径由同一个入口决定，调用方无法只读不抓。

**列表首屏缺正文的比例很高。** `articles` 297 篇、`article_contents` 193 行，缺 104 篇；列表前 20 条（按 `published_at` 倒序）分布为 `NONE 8 / fetch 9 / feed 3`。库内正文来源分布 `excerpt 77 / feed 61 / fetch 55`。`needs_full_text`（`airss/feed/content.py:794`）对 `excerpt` 也返回 True，所以首批点击里约 40% 会落到外站抓取。

**响应体积。** `json.dumps` 后平均约 29KB/篇，gzip 后约 1/2.8，即约 10KB/篇。40 条缓存的内存占用上限约 900KB，可接受。

## Goals / Non-Goals

**Goals**

- 让「重复打开同一篇」变成零网络、零骨架屏。
- 让「打开列表顶部那几篇」尽可能命中缓存，而不引入隐式外站抓取。
- 把「读本地」与「抓外站」在接口层显式分开，使自动行为不可能误升级为外站请求。

**Non-Goals**

- 不做服务端正文缓存或 HTTP 缓存头（ETag / Cache-Control）。正文来自 SQLite 点查，已足够快，服务端缓存收益小、失效复杂。
- 不做入库后批量补抓（原方案 A）。它会把系统行为从「用户点开才抓」改成「后台主动抓」，与本次「自动行为不得转外站」的约束直接冲突。
- 不做跨会话持久化缓存（IndexedDB / localStorage）。正文体积大、易失效，会话内 LRU 已能覆盖主要场景。
- 不改动 `source='excerpt'` 的升级策略本身。哪些 excerpt 值得抓仍是打开时的判断，本次只保证自动路径不碰它。

## Decisions

### 1. 在既有接口上加 `local_only` 参数，而非新开接口

`GET /api/articles/{id}/content` 增加可选布尔查询参数 `local_only`，默认 `false` 保持既有语义。分支位置在 `airss/api/article_routes.py:327`：

```python
if not local_only and (force or feed_content.needs_full_text(stored)):
    stored = await feed_content.fetch_full_content(...)
```

**为什么不是新接口**：正文响应的形状、错误文案、`available` 判定（`_content_response`，`airss/api/article_routes.py:153`）都需要与现有一致；两套接口会在后续演进中分叉。一个参数把差异压缩到一行判断。

**为什么不是「客户端自己判断要不要抓」**：`needs_full_text` 依赖库内状态（是否有行、来源是否为 excerpt、是否为老版本 Telegram 菜单垃圾），客户端拿不到这些信息。判断必须留在服务端。

**local_only 且无正文时不写失败记录**：`save_content_error`（`airss/feed/content.py:842`）的存在意义是「失败也要留一行，否则每次打开都会重试一次外部请求」。预取没有发起请求，写入失败行会把 8 篇文章污染成「已知失败」，反而掩盖真实状态。因此 local_only 路径直接返回 `None`，不落库。

### 2. 前端缓存做成模块级 LRU，不用 Pinia store

`frontend/src/utils/contentCache.ts` 导出 `get/set/has/clear`，内部 `Map` 加访问序维护。容量 40。

**为什么不是 Pinia store**：缓存是纯数据搬运，没有需要响应式的消费者——`ReadingView` 在 `open()` 时同步读一次即可。放进 store 会引入「缓存变化触发重渲染」的假依赖，还得为它写 action 与持久化策略。

**为什么是 40**：一页 50 条，40 条覆盖用户在一次浏览中实际可能点到的大部分；按 23KB/条估算约 900KB，低于浏览器对单个 SPA 内存的敏感阈值。命中率对容量的敏感度在 40 之后明显下降（列表翻页后旧条目基本不再被点击）。

**为什么用访问序而非插入序**：翻回上一篇是常见动作（对照阅读、来回确认），插入序会把刚看过的条目先淘汰掉。

### 3. 空闲预取取前 5 条，用 `requestIdleCallback` 加兜底

`loadArticles`/`loadMore` 完成后调度一次预取：取本页前 5 条的 id，逐条 `local_only` 请求，命中即写入缓存。

**为什么是 5 条**：首屏点击集中在最上面几条。5 条 × 10KB（gzip）= 50KB 空闲流量，即使全部未命中（直接跳过）也只产生 5 次本地查询，代价可忽略。

**为什么用 `requestIdleCallback`**：预取必须让位于首屏渲染与用户交互。没有该 API 的环境（Safari 旧版）退化为 `setTimeout(…, 300)`，行为一致只是时机不精确。

**为什么逐条串行而不是并发**：每次请求只是一次 SQLite 点查加消毒（3~4ms），串行的总代价约 20ms，远低于并发带来的连接与调度开销，且天然不会在切换视图时留下一堆在途请求。

### 4. 悬停预取：150ms 延时、并发 2、5s 放弃

`ArticleList.vue` 的行加 `@mouseenter` / `@mouseleave`，仅桌面端绑定（`ui.isMobile` 为真时不绑）。计时器在 `mouseleave` 时清除。

**为什么是 150ms**：低于 100ms 会把「鼠标从列表上方划到下方」途经的每一行都算作意图；高于 250ms 会让用户感觉「停都停了还没动静」。150ms 大致是「视线已落在该行」的下界。

**为什么限制并发 2**：悬停意图可能连续触发（沿列表上下移动）。不限制会同时向外站发十几个请求。2 是「足够快」与「不像爬虫」之间的折中。

**为什么 5s 放弃**：外站抓取本身有超时，但排队 + 抓取叠加后可能超过用户耐心。超过 5s 的结果用户已经不在看那一行，写入缓存的价值低于占用带宽。

**为什么悬停是唯一允许外抓的自动行为**：滚动、轮询、切换视图都是「浏览」而非「选择」。鼠标停在某一行是当前交互里最接近「我要看这篇」的显式信号，短于点击但强于滚动。

### 5. 打开链路：缓存优先，去串行

`ReadingView.open()`（`frontend/src/views/ReadingView.vue:260`）改为：

```ts
const cached = cache.get(target.id)
content.value = cached ?? null
contentLoading.value = !cached
void feeds.markRead(article, true)   // 原为 await
```

`markRead` 改成不等待，是因为已读状态与正文渲染没有数据依赖，而它是一次独立的 PATCH 往返（实测在本机 5ms 量级，但在真实网络下几十到几百毫秒）。失败不影响正文，原有错误处理保留。

### 6. 缓存写入点统一在「拿到完整正文」处

三处写入：`open()` 成功拿到正文、`handleFetchFullContent` 成功、悬停预取成功。`clear()` 在登出时调用。

**为什么不在预取统一写入**：预取只拿到本地存量，可能与随后手动重新抓取的完整正文冲突。以「最后一次成功取得的正文」为准更符合直觉，也让 `handleFetchFullContent` 的重新抓取天然覆盖缓存。

## Risks / Trade-offs

**[缓存与库内正文可能不一致]** 用户在另一个标签页重新抓取了同一篇，本标签页缓存仍是旧的 → 手动重新抓取会覆盖缓存；跨标签页不处理，刷新页面即恢复。当前应用是单标签页使用习惯，接受此限制。

**[悬停预取导致外站请求量上升]** 用户快速浏览 50 条时，可能触发十几次外站抓取 → 并发限制 2 + 5s 放弃 + 已有缓存跳过，最坏情况约每分钟 24 次；相比「每篇都靠点击触发」在数量级上一致，只是提前了。

**[local_only 参数被前端误用]** 若某个需要完整正文的调用方漏传，会拿到空正文 → 默认值为 `false`，只有显式声明才进入只读模式；预取与打开链路分别显式传值，其余调用方不受影响。

**[缓存命中后看不到正文更新]** 源站修订文章后，缓存仍展示旧版 → 工具栏的「重新抓取全文」始终走完整路径并覆盖缓存；用户有显式手段获取最新版。

## Migration Plan

无数据迁移、无 schema 变更、无配置项。后端与前端可分别独立发布：

1. 先发布后端（新增可选参数，旧前端不传即保持原行为）。
2. 再发布前端（开始使用 `local_only`、缓存与预取）。
3. 回滚：前端回退即恢复到「每次打开都请求」的旧行为；后端参数保留不影响任何旧调用方。

## Open Questions

- 空闲预取的条数（5）与悬停延时（150ms）是否需要暴露为设置项？当前按固定值实现，若后续出现「弱网环境预取反而拖慢」的反馈再考虑。
