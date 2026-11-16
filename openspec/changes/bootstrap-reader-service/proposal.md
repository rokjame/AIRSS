# Proposal

## Why

AIRSS 要做一个可自部署、多设备访问、支持多人共享订阅的 RSS 阅读服务。

可参考的实现 MrRSS 在架构上假设"单机单用户"：阅读状态直接写在 `articles` 行上（`is_read` / `is_favorite` / `is_read_later` / `is_hidden`），`settings` 是全局 KV 表，整个 HTTP 层没有鉴权（`docs/SERVER_MODE/README.md` 明确写着 "this server does not provide a user login"）。这个假设与"多人共享订阅"直接冲突，且无法通过局部修改达成：一旦存在第二个用户，"这篇文章我读没读过"就不再属于文章本身，而属于"某人与某篇文章的关系"。

因此需要在写第一行业务代码之前，先把数据模型和权限边界固定下来。这类结构性决定一旦被实现固化，后期迁移成本远高于现在思考的成本。

## What Changes

- 建立三层内容模型：`feeds`（内容池，URL 全局唯一）→ `articles`（所有用户共享的只读内容）→ `subscriptions` + `user_article_state`（每用户视图与状态）。
- 阅读状态从 `articles` 拆出到 `user_article_state`，主键 `(user_id, article_id)`，采用懒创建（状态行不存在 = 未读、未收藏）。
- **BREAKING**（相对 MrRSS 的模型）：`category` 与 `position` 从 `feeds` 移到 `subscriptions`——同一个源被不同用户归入不同分类是正常需求，这两个字段本质上是"某人的订阅"的属性，不是"源"的属性。
- 新增 `users` 表与 `admin` / `member` 两种角色；所有 `/api/*` 除登录与健康检查外一律要求鉴权。
- 公共源池采用管理员策展制：只有 `admin` 能把源设为 `public`，普通用户只能添加 `private` 源。
- 未读计数去规范化存储在 `subscriptions.unread_count`，由入库与标记已读两条写路径维护，并有周期性重算兜底。
- 抓取调度保持 per-feed 语义（与用户数无关）：智能刷新间隔、失败指数退避、错峰启动、并发池限流。
- 以 AI 作为核心能力而非附加功能：文章摘要、翻译、文章范围问答、批量阅读总结、事件聚合、语义搜索、朗读、自动标签、实体追踪、长期知识关联。AI 结果按"文章内容 + 处理类型 + 模型 + 提示词版本"缓存并在用户间共享，使成本随文章量而非用户数增长。
- 新增每用户知识库：用户上传的文档与手动收藏的文章构成个人可检索内容集合，供助手跨文档问答并标注来源。知识库复用文章语义索引的向量存储，不引入第二套检索机制。
- 客户端布局为可伸缩三栏：左侧导航、中间列表、右侧 AI 助手面板。左右两栏宽度可调并持久化，窄屏下降级为抽屉与全屏面板。
- 客户端为响应式 Web 应用并以 PWA 形式提供移动端安装能力，不打包任何桌面外壳。
- 明确排除的能力：桌面托盘、窗口控制、自动更新、广告位、单实例锁、IMAP 邮件源、FreshRSS/Miniflux 双向同步、全文搜索引擎、相关性评分排序。

## Capabilities

### New Capabilities

- `identity/user-auth`: 账号注册与登录、会话令牌、`admin` / `member` 角色判定与权限边界（谁能创建公共源、谁能管理他人账号）。
- `content/feed-ingestion`: 订阅源的类型识别与抓取（RSS/Atom、XPath、Script）、URL 规范化去重、抓取队列与并发池、失败退避与智能刷新间隔。
- `content/public-catalog`: 公共源池的策展——管理员上架与下架、可见性切换、无人订阅源的回收策略。
- `reading/subscriptions`: 用户的订阅关系、per-user 分类与排序、订阅可见性过滤、未读计数维护。
- `reading/article-state`: 每用户阅读状态（已读、收藏、稍后读、隐藏）、文章列表的过滤与分页、状态变更的增量通知。
- `intelligence/ai-assist`: 摘要、翻译、文章范围问答、批量阅读总结、朗读、常驻助手面板，以及 AI 服务商配置、结果缓存、用量计量与预算控制。
- `intelligence/semantic-index`: 文章向量入库、语义检索、跨源事件聚合、长期知识关联，以及基于向量的主题归并。
- `intelligence/content-enrichment`: 入库时的 AI 抽取——自动标签、实体与实体时间线，以及这些信息在筛选与视图中的使用。
- `intelligence/knowledge-base`: 每用户知识库的文档上传、收藏文章入库、切分与向量化、跨文档问答与引用、容量边界。
- `interop/opml`: OPML 导入与导出，含批量订阅、分类恢复与源去重。
- `client/mobile-shell`: 移动端优先的 Web 客户端形态、可伸缩三栏布局、PWA 安装条件、离线阅读缓存与未读角标。

### Modified Capabilities

无。本 change 是项目的第一个 change，`openspec/specs/` 下尚无既有能力。

## Impact

- 全新代码库。`d:/Code/ai/AIRSS` 当前只有 OpenSpec 脚手架（`.codebuddy/` 与 `openspec/`），没有任何业务代码。
- 技术栈：Python 3.13 + FastAPI + SQLite 服务端，Vue 3 / TypeScript 前端，以单容器镜像交付。
- 外部依赖：实例级 AI 服务商配置（OpenAI 兼容协议为主，兼容本地模型网关），以及可选的向量服务；无 AI 配置时阅读功能必须完整可用。
- 参考实现 MrRSS 位于 `d:/Code/ai/MrRSS`，许可证为 GPLv3。只借鉴其数据结构与调度策略的设计思路，不复制源码，避免许可证传染。
- 运行环境已具备：Python 3.13.13、Node 24.20.0、Docker 29.7.2。需要新增的依赖都在虚拟环境内，不污染系统 Python。
- 无存量数据、无外部 API 消费者、无兼容性负担，因此所有 schema 决定都可以按最优形态一次性落地。
