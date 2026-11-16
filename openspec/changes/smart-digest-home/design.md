# Design: 智能聚合主页与界面主题矢量修复

## Context

见 `proposal.md`。AIRSS 后端已经拥有基于 72 小时滑动窗口与语义向量的事件聚类引擎（`airss/search/events.py`）以及两阶段 Map-Reduce 批量摘要管线（`airss/ai/batch.py`）。前端目前缺乏一个面向日常概览的独立高密度卡片主页；同时侧边栏助手面板和文章列表存在硬编码色彩与通用图标等主题脱节遗留。

## Goals / Non-Goals

**Goals:**
- 构建一个响应式自适应卡片流主页（`HomeView.vue`），聚合跨源事件、深度摘要与行业脉冲；
- 主页提供直观的时间跨度筛选（今日 24h、近 3 天、近 7 天），并能与现有三栏经典阅读视图平滑联动；
- AI 伴读助手面板（`AssistantPanel.vue`）彻底淘汰硬编码紫色，全面跟随主题主色 `var(--primary-color)`；
- 绘制专属于 AIRSS 的纯手绘 SVG「思维火花 / 灵感脉冲」矢量组件，替换通用现成灯泡图标；
- 消除单订阅源视图下文章列表（`ArticleList.vue`）机械重复出现的订阅源名称胶囊。

**Non-Goals:**
- 不重写后端的底层聚类算法，直接复用已验证的 `/api/events` 向量聚类端点；
- 不在初次加载时无限制消耗用户 AI 额度，未缓存摘要采用按需轻量级触发。

## Decisions

### 1. 响应式卡片流布局架构 (CSS Grid Auto-fit)
- **决策**：采用 CSS Grid Auto-fit 响应式网格搭配弹性卡片自适应高度，而非绝对定位的重量级 JS Masonry 库。
- **理由**：
  - CSS Grid 在现代浏览器中拥有极佳的硬件加速渲染性能，卡片按自左向右、自上而下的自然阅读顺序流动；
  - 手机端自适应为单列，平板为双列，大屏为 3~4 列，卡片高度由内容（摘要长短、封面图、多源徽标数量）自适应撑开；
  - 避免引入第三方 Masonry 库带来的额外包体积和跳变抖动（reflow）。

### 2. 卡片流的组件分治与复用
- **决策**：在 `frontend/src/views/home/` 下拆分结构清晰的原子卡片：
  - `HomeEventCard.vue`：跨源事件聚焦卡片，展示核心事实提炼与多家媒体交叉信源标签，支持一键展开多方报道；
  - `HomeDigestCard.vue`：长文深度 TL;DR 摘要卡片，展示提炼要点、作者与预计阅读时间；
  - `HomePulseCard.vue`：快速脉冲卡片，收拢简短资讯与动态；
  - `HomeHeader.vue`：主页顶部控制台，提供时间段切换与全局统计指示。

### 3. 主页与经典三栏阅读的导航联动
- **决策**：新增 `/home` 路由，在 `SidebarNav.vue` 顶部导航栏增加「今日主页」一级入口；用户在主页点击任意卡片文章或“查看全文”按钮，直接通过 Router 传参跳转到 `/unread` 或 `/a/:id` 并展开该文章的沉浸阅读视图。

### 4. 主题设计令牌严格跟随与手绘组件
- **决策**：
  - 在 `AssistantPanel.vue` 中，移除所有 `from-indigo-600 to-violet-600`，改用 `bg-[var(--primary-color)]` 和 `bg-[var(--primary-color)]/10`；
  - 创建 `AssistantSparkArt.vue`（手绘纯 SVG 矢量艺术组件，融入科技微光与罗盘脉络几何线条），替代通用 `BulbOutlined`；
  - 在 `ArticleList.vue` 中增加 `v-if="feeds.scope !== 'feed'"` 判断，避免单源视图下每张卡片都挂着相同的源名称胶囊。

## Risks / Trade-offs

- **[Risk]** 某些较新的文章可能尚未生成嵌入向量，导致事件聚类暂时未覆盖。
  - **Mitigation**: 主页同时加载已聚类的焦点事件与时间线最新高分长文，未聚类文章以深度卡片或脉冲流形式展示，保证内容充实完整。
- **[Risk]** 极端窄屏下多源徽标溢出。
  - **Mitigation**: 多源标签采用 flex-wrap 配合横向截断与浮动气泡（`a-tooltip`）。
