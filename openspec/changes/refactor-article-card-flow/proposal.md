# Proposal

## Why

当前文章列表采用固定槽高的虚拟滚动（`ROW_HEIGHT = 104px`），在面对变长图文内容（多行标题、摘要及来源元数据）时发生高度死锁。`justify-center` 将超高内容反向挤压，导致顶部来源胶囊被上边框削顶、底部摘要被下边框横切裁切，且卡片之间间距仅 8px 导致视觉严重黏连，完全失去了 `design.md` 规定的呼吸感与优雅度。本次重构旨在彻底消除裁切、重塑开阔呼吸感。

## What Changes

- **重构虚拟滚动为自然流式自适应卡片**：废除强制写死的固定槽高，卡片根据标题与摘要内容自适应撑开高度，杜绝任何图文裁切或上下卡片重叠。
- **落实充裕留白与独立呼吸感**：
  - 卡片内部四周提供真正的 `p-4`（16px）黄金内边距，确保内容与边框之间具备充足的安全缓冲区。
  - 卡片与卡片之间采用 `mb-3.5`（14px）的模块外边距，形成鲜明独立的悬浮卡片层次。
- **行数与排版规范化**：标题保留最多 2 行（`line-clamp-2`），摘要经过清洗后自然渲染最多 2 行（`line-clamp-2`），无摘要时卡片自然缩短高度，保持紧凑从容。
- **视觉层级精修**：保留已实现的彩色来源胶囊、未读实体 Indigo 指示竖条与收藏/稍后读右上避让区域。

## Capabilities

### New Capabilities
- `article-list-layout`: 文章列表自然流式自适应卡片与留白呼吸感规范。

### Modified Capabilities
<!-- 本项目暂无已归档的主规范文件 -->

## Impact

- **Affected Components**: `frontend/src/components/ArticleList.vue`
- **Affected Documentation**: `design.md`
- **Dependencies**: 无新增外部依赖，依然复用现有的触底分页加载逻辑（`loadingMore`）保持高性能。
