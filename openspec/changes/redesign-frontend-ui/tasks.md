# Tasks

## 1. 基础设施与主题系统构建

- [x] 1.1 在 frontend 目录下安装 `ant-design-vue@^4.2.6` 与 `@ant-design/icons-vue@^7.0.1`，验证 `npm run build` 可正常识别模块
- [x] 1.2 创建 `frontend/src/stores/theme.ts`，实现模式切换（亮/暗/跟随系统）、强调色配置、毛玻璃强度与动效偏好管理，并通过单元测试验证
- [x] 1.3 在 `frontend/src/App.vue` 引入 `a-config-provider`，注入主题算法（defaultAlgorithm / darkAlgorithm）与自定义 Token，并在 `style.css` 完善毛玻璃与物理缓动全局类

## 2. 全局外壳与导航系统重构

- [x] 2.1 重构 `SidebarNav.vue`：接入 Ant Design 图标系统、流光未读徽章与平滑折叠交互，验证收起展开正常
- [x] 2.2 重构 `AppShell.vue`：应用亚克力高斯模糊（`backdrop-blur-xl` + 细边框高光）、平滑物理拖拽手柄与移动端滑入抽屉
- [x] 2.3 在导航底部实现现代化用户卡片与快捷操作菜单，提供主题抽屉唤起、设置中心入口与退出登录选项

## 3. 核心新增模块实现（主题、设置、管理）

- [x] 3.1 实现 `ThemeDrawer.vue` 主题管理抽屉：提供深浅双色切换、5 套预设强调色盘、毛玻璃滑块与动效开关，支持即时预览生效
- [x] 3.2 实现 `SettingsView.vue` 分栏式设置中心：集成阅读排版配置、OPML 导入导出及 AI 协作偏好，并在 `router.ts` 配置 `/settings` 路由
- [x] 3.3 实现 `AdminUsersView.vue` 用户管理与用量大盘：采用 Ant Design `a-table` 展示用户列表，支持开放注册切换与 AI 费用进度条，在 `router.ts` 配置 `/admin/users` 并添加管理员权限守卫
- [x] 3.4 改造 `ProfileView.vue`：精简冗余堆叠项，重构为优雅的个人信息与安全中心

## 4. 现代化阅读流与助手面板升级

- [x] 4.1 重构 `ArticleList.vue`：应用现代流光卡片布局、物理非线性悬浮微动效（translateY + 柔和投影）与平滑过渡
- [x] 4.2 重构 `ArticleToolbar.vue` 与 `ArticleReader.vue`：实现吸顶高斯模糊工具栏、自适应字号行距渲染与平滑文章切换
- [x] 4.3 升级 `AssistantPanel.vue`：优化悬浮半透明玻璃卡片抽屉、消息流平滑物理气泡与折叠式引用来源

## 5. 质量保证与集成验证

- [x] 5.1 运行前端自动化测试 `npm run test`，验证所有测试用例正常通过
- [x] 5.2 运行前端构建命令 `npm run build`，验证无 TypeScript 类型错误且资源打包正常
- [x] 5.3 检查移动端、窄屏与宽屏响应式表现，验证深浅色主题切换下全局无样式瑕疵
