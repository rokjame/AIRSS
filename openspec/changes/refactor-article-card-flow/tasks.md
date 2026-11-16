# Tasks

## 1. 列表重构与自适应卡片实现

- [x] 1.1 改造 `frontend/src/components/ArticleList.vue`，移除固定高度槽位与虚拟滚动切片逻辑，改为标准自然流式布局
- [x] 1.2 为卡片配置 `p-4`（16px）内边距与 `space-y-3.5`（14px）外边距，重塑开阔呼吸感与物理独立感
- [x] 1.3 规范化标题与摘要排版（标题 `line-clamp-2`，摘要 `line-clamp-2`），杜绝任何文字横切或边框冲撞
- [x] 1.4 保留彩色来源胶囊、未读实体指示条、右上角操作避让及触底分页加载（`loadingMore`）

## 2. 测试与验证

- [x] 2.1 更新并执行 `frontend/src/__tests__/reading-navigation.spec.ts`，验证文章列表流式渲染通过测试
- [x] 2.2 运行 `npm test --prefix frontend`，确保前端全量测试用例 100% 通过
- [x] 2.3 运行 `npm run build --prefix frontend`，确保 `vue-tsc` 类型检查与 Vite 生产构建 0 报错
