# Design

## Context

AIRSS 当前前端基于 Vue 3 + Vite + Tailwind CSS v4 + Pinia 构建，整体工程结构清晰，具备完善的 API 封装与状态管理。但现有界面视觉简陋、纯暗黑硬切、缺乏现代组件体系与动效支持，且设置项、用户管理与主题控制严重缺失。详见 `proposal.md`。

## Goals / Non-Goals

**Goals:**
- 在保持现有 Vue 3 核心架构稳定的前提下，引入 `ant-design-vue 4.x` 及 `@ant-design/icons-vue`。
- 构建 Design Token 与 `a-config-provider` 动态主题管道，支持深浅双色、跟随系统、多套品牌色及紧凑度切换。
- 基于 `UI/UX Pro Max` 设计体系，打造亚克力高斯模糊（Backdrop Blur）、细边框高光（Rim Light）与物理非线性缓动曲线（`cubic-bezier(0.16, 1, 0.3, 1)`）。
- 重构页面与信息架构：解耦拥挤的个人中心，新增独立的「设置中心」（Settings）、「主题外观抽屉」（ThemeDrawer）与管理员专属的「用户管理」（UserAdmin）。
- 全面现代化改造 AppShell、导航侧栏、文章流瀑布流卡片与右侧 AI 助手面板。

**Non-Goals:**
- 不修改后端 Python FastAPI 服务端接口及数据库 Schema，完全复用现有 `/api/*` 接口。
- 不引入重型 React 生态或非必要第三方依赖。

## Decisions

### 1. 技术栈演进：Vue 3 + ant-design-vue 4.x
- **决策**：在现有 Vue 3 工程中引入 `ant-design-vue 4.x`。
- **理由**：工程现有的路由、Pinia Store（`feed`、`session`、`assistant`、`ui`）、SSE 流式通信封装均深度依托 Vue 3。引入 `ant-design-vue` 既能享受到 Ant Design 规范的高品质组件与 CSS-in-JS Token 系统，又能以最小成本保证平滑迁移。
- **替代方案**：重写为 React + antd 5.x，成本极高且容易引入稳定性风险。

### 2. 双层样式体系：ConfigProvider Token + Tailwind 4 实用类
- **决策**：底层原子组件（按钮、输入框、表格、开关、进度条、下拉菜单）由 `a-config-provider` 注入 Ant Design Tokens；布局、亚克力毛玻璃、高斯模糊遮罩与微动效由 Tailwind CSS 4 实用类驱动。
- **理由**：发挥各自优势，antd 保证组件的严谨与无障碍性，Tailwind 负责现代化的 Glassmorphism 质感与微动效。

### 3. 主题与视觉状态统一收敛于 useThemeStore
- **决策**：创建 `frontend/src/stores/theme.ts`，统一管理：
  - `mode`: `'light' | 'dark' | 'auto'`
  - `primaryColor`: 十六进制颜色代码（默认 Ant Design Blue `#1677ff`，备选极光绿、幻影紫等）
  - `glassLevel`: `'off' | 'soft' | 'balanced' | 'strong'`
  - `motion`: `'smooth' | 'reduced'`
- **理由**：通过监听系统亮暗偏好及响应用户操作，不仅向 `a-config-provider` 传递算法（`theme.defaultAlgorithm` / `theme.darkAlgorithm`），同时在 HTML 根节点切换 `.dark` 类和 CSS 变量，确保全局风格完全一致并实时持久化。

### 4. 信息架构重组与路由扩展
- **决策**：在 `router.ts` 中新增 `/settings`（设置中心）与 `/admin/users`（用户管理，设路由守卫校验 `isAdmin`），并将主题管理封装为随时可从导航或快捷键唤起的沉浸式抽屉组件。
- **理由**：解决功能堆砌在 `ProfileView` 中的问题，让日常阅读、偏好配置与管理审计权责分明。

## Risks / Trade-offs

- **[性能风险] 移动端或低性能 GPU 下多层 Backdrop Blur 引起掉帧**
  → *缓解措施*：在 `useThemeStore` 中提供毛玻璃强度调节选项，对低性能设备允许切换为纯色/半透明无模糊模式；遵循 `prefers-reduced-motion` 媒体查询自动降级过渡动效。
- **[样式隔离风险] Tailwind Preflight 与 Ant Design 全局重置样式可能存在细微冲突**
  → *缓解措施*：在 CSS 入口合理编排导入顺序，并在必要时为 Ant Design 根容器配置精确的层级约束。
- **[暗黑模式颜色穿透] 弹窗与抽屉在暗黑模式下底层文字透光**
  → *缓解措施*：`a-config-provider` 中统一注入 `colorBgElevated` 与 `colorBgContainer`，确保深色背景层级分明。

## Migration Plan

1. **依赖与原子基础设施**：在 `frontend` 安装 `ant-design-vue` 和 `@ant-design/icons-vue`，建立 `theme.ts` 状态与全局 Provider 外壳。
2. **全局 AppShell 与导航重构**：改造 `AppShell.vue` 与 `SidebarNav.vue`，实现亚克力毛玻璃侧栏与现代化折叠/抽屉。
3. **新增核心能力视图**：实现 `SettingsView.vue`、`AdminUsersView.vue` 与 `ThemeDrawer.vue`，并完善路由配置。
4. **现代化阅读流组件打磨**：升级 `ArticleList.vue`、`ArticleReader.vue`、`ArticleToolbar.vue` 及 `AssistantPanel.vue` 的交互与视觉。
5. **单元测试与全流程回归验证**：运行 `npm run test` 与构建检查，确保无类型错误且所有现有业务功能正常运作。
