# Design

## Context

见 `proposal.md`。当前 `ArticleList.vue` 使用了定高（`ROW_HEIGHT = 104px`）的虚拟滚动切片逻辑。由于单行高度固定且父级容器设置了 `overflow-hidden` 与 `justify-center`，在图文混排（来源、2行标题、多行摘要）时造成严重高度越界与文字裁切。

## Goals / Non-Goals

**Goals:**
- 将文章列表组件彻底重构为**自然流式卡片**，让 DOM 高度由卡片内容自然撑开。
- 落地 `design.md` 黄金排版规范：四周严格保持 16px（`p-4`）内边距，卡片间保持 14px（`mb-3.5`）间距。
- 保证标题与摘要的最大行数约束合理且不裁切（标题 `line-clamp-2`，摘要 `line-clamp-2`）。
- 结合原有的触底加载（`loadingMore`）保持高性能平滑滚动。

**Non-Goals:**
- 不修改文章数据获取 API 与 store 数据模型。
- 不影响阅读器右侧沉浸式正文与左侧侧边栏的交互逻辑。

## Decisions

### 1. 废除固定槽高的虚拟滚动，转用自然流动布局
- **决策**: 移除 `slice`、`topPad`、`bottomPad` 和 `ROW_HEIGHT`，改为直接遍历渲染当前已加载的 `articles` 数组。
- **原因**: 列表单批文章仅有 30~50 篇，现代浏览器渲染百级 DOM 具有极高渲染帧率与零重绘卡顿；自然流动布局能让每张卡片根据内容自适应高度，根治文本裁切与上下边界撞车问题。
- **替代方案**: 动态高度测量虚拟滚动（如使用 `ResizeObserver` 逐行缓存动态高度）。该方案在 Vue 模板中增加大量重流开销和闪烁跳动风险，复杂度极高，而 RSS 阅读器列表通常带触底加载，自然流式布局性价比与稳定性最高。

### 2. 严格的卡片盒模型与微层次结构
- **决策**: 
  - 外层容器：`p-3.5 space-y-3.5`（提供列表两侧呼吸与卡片间 14px 留白）；
  - 卡片本体：`p-4 rounded-2xl bg-[var(--bg-surface-raised)] border border-[var(--border-subtle)] shadow-xs hover:shadow-md hover:-translate-y-0.5 spring-transition`；
  - 内部文字排版：
    - 首行：来源彩色胶囊（`getFeedBadgeClass`）+ 时间戳 + 未读/收藏微标记，右侧预留操作避让区；
    - 中部：文章标题 `text-sm font-bold text-[var(--text-primary)] line-clamp-2 mt-2 leading-snug`；
    - 底部：摘要 `text-xs text-[var(--text-muted)] line-clamp-2 mt-1.5 leading-relaxed`（若无有效摘要则不占位渲染）。
- **原因**: 彻底恢复 `design.md` 定义的高质感与立体呼吸感，消除“挤在一堆”的压抑感。

## Risks / Trade-offs

- **[列表加载数千篇文章时的 DOM 压力]** → 通过既有的触底加载（`onScroll` 接近底部时触发 `emit('loadMore')`，单批 30 篇）天然控制 DOM 上限，既平滑又轻量。
- **[单元测试用例对虚拟滚动 DOM 的假设断言]** → 检查并更新 `reading-navigation.spec.ts` 中针对列表项渲染的测试，适配自然流式卡片节点结构。
