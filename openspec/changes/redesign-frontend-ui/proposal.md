# Proposal

## Why

当前 AIRSS 前端界面在视觉表现与信息架构上存在显著缺陷：
1. 视觉简陋生硬，采用纯黑与简单边框堆砌，缺乏现代设计系统、景深层级、高斯模糊质感与物理非线性动效；
2. 功能组织混乱，设置、AI 服务状态、开放注册开关与用量统计全部杂糅在单一的“我的”页面，缺乏清晰的功能边界；
3. 缺少核心系统能力，包括主题切换与视觉个性化（Theme Management）、系统与阅读偏好设置（Settings Center）以及独立的管理员用户管理（User Management）。

本变更通过引入企业级组件库 `ant-design-vue` 结合 `UI/UX Pro Max` 设计体系，对前端进行系统化重构，打造优雅、丝滑、信息丰富且具有亚克力质感的现代化 RSS 阅读与 AI 协作平台。

## What Changes

- **引入 Ant Design Vue 与现代设计体系**：在 Vue 3 工程中接入 `ant-design-vue 4.x` 及 `@ant-design/icons-vue`，建立 Design Token 系统与全局自适应样式。
- **UI/UX Pro Max 视觉与动效升级**：实现多层高斯模糊（Glassmorphism / Backdrop Blur）、细边框高光倒角、自然物理非线性缓动（`cubic-bezier(0.16, 1, 0.3, 1)`）及微交互反馈。
- **新增主题管理中心（Theme Management）**：支持浅色/暗黑/跟随系统切换、多种品牌强调色盘切换、毛玻璃背景模糊级别调节、排版紧凑度配置，持久化并即时生效。
- **新增系统设置中心（Settings Center）**：提供分栏式设置面板，涵盖通用与阅读排版偏好（字号、行距、排序规则）、订阅与 OPML 导入导出、AI 协作偏好（目标语言、精细度）。
- **新增管理员用户与用量管理中心（User & Usage Admin）**：重构个人中心与后台管理，提供 Ant Design 表格化用户管理、开放注册动态开关、AI 用量可视化进度与多维度报表。
- **重构 AppShell 与阅读交互外壳**：重构左侧导航栏、文章信息流卡片与右侧 AI 助手半透明抽屉交互，优化响应式适配与视觉呼吸感。

## Capabilities

### New Capabilities
- `theme-management`: 主题与视觉外观管理能力，提供深浅模式切换、强调色配置、毛玻璃透明度调节与全局动态 Token 响应。
- `settings-center`: 系统与个人偏好设置能力，管理阅读排版、数据导入导出、AI 辅助参数及本地持久化配置。
- `user-admin`: 管理员用户管理与用量审计能力，提供用户列表表格展示、注册准入控制与 AI 预算用量仪表盘。
- `modern-reader-ui`: 现代化阅读器外壳与文章流视觉交互，集成三栏自适应布局、流畅物理动画与沉浸式阅读排版。

### Modified Capabilities
<!-- 无修改的现有 spec -->

## Impact

- **前端依赖**：新增 `ant-design-vue@^4.2.6` 与 `@ant-design/icons-vue@^7.0.1`。
- **路由与视图**：
  - 新增设置中心模态框/抽屉或路由 `/settings`；
  - 新增管理员用户管理视图 `/admin/users`；
  - 重构 `ProfileView.vue`、`AppShell.vue`、`SidebarNav.vue`、`ArticleList.vue`、`AssistantPanel.vue`。
- **状态管理**：新增 `theme.ts` Pinia store 管理主题与视觉个性化状态。
- **现有后端 API**：完全复用已有的 `/api/admin/users`、`/api/admin/settings`、`/api/admin/ai/usage`、`/api/auth/*` 等接口，无需破坏性修改后端接口。
