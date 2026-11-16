# Tasks: 智能聚合主页与界面主题矢量修复

## 1. 修复 AI 伴读助手与单源卡片主题脱节缺陷

- [x] 1.1 原创手绘纯 SVG 矢量艺术组件 `AssistantSparkArt.vue`（思维火花/灵感脉冲），并在 `AssistantPanel.vue` 中替换通用 `BulbOutlined` 灯泡图标与残余字符
- [x] 1.2 彻底重构 `AssistantPanel.vue`，清除所有硬编码紫色（`from-indigo-600`、`bg-indigo-600`、`shadow-indigo-500` 等），全量绑定 CSS 动态设计令牌 `var(--primary-color)`
- [x] 1.3 优化 `ArticleList.vue`，在单源模式（`feeds.scope === 'feed'`）下条件隐藏卡片顶部的订阅源名称胶囊，并在复合视图下升级为温和的 `color-mix` 色彩池
- [x] 1.4 运行既有前端单元测试验证助手与列表卡片改动无任何功能或回归错误

## 2. 构建智能信息聚合主页与卡片流系统

- [x] 2.1 创建 `HomeEventCard.vue` 跨源焦点事件卡片，支持核心事实提炼展示、多家信源标签展示与一键展开对比
- [x] 2.2 创建 `HomeDigestCard.vue` 深度长文速览卡片，展示提炼要点、作者、封面与预估阅读时长
- [x] 2.3 创建 `HomeHeader.vue` 主页控制台组件，支持时间跨度筛选（今日 24h、近 3 天、近 7 天）与数据指标统计
- [x] 2.4 构建 `HomeView.vue` 响应式自适应卡片流（CSS Grid Auto-fit 现代瀑布流），对接现有 `/api/events` 与文章接口

## 3. 全局路由与导航联动

- [x] 3.1 更新 `router.ts`，配置 `/` 默认引导至主页 `/home`，并无缝兼容三栏阅读路径
- [x] 3.2 更新 `SidebarNav.vue`，在侧边栏增加「今日主页」一级入口与手绘矢量微图标
- [x] 3.3 实现主页卡片直达三栏阅读交互：点击卡片或“阅读全文”时平滑跳转至阅读器并自动选中文章

## 4. 自动化测试与打包验证

- [x] 4.1 编写 `home-view.spec.ts` 单元测试，全面覆盖主页时间筛选、卡片交互与路由跳转逻辑
- [x] 4.2 运行全量单元测试（`npm test --prefix frontend`）与生产构建（`npm run build --prefix frontend`），确保测试与类型校验 100% 通过

## 5. 日期分割、每日分类智能简报与按钮美学重塑

- [x] 5.1 修复顶栏「刷新」与「三栏阅读」按钮样式，全面淘汰生硬的默认 `a-button`，换用定制灵动设计令牌按钮，并排查优化全站类似按钮
- [x] 5.2 确保系统首页默认展示主页（修复 `LoginView.vue` 登录跳转、`router.ts` 通配重定向与左上角 Logo 点击导航）
- [x] 5.3 构建每日智能简报组件 `HomeBriefingCard.vue`，支持每日焦点事件宏观提炼、各分类要闻雷达与一键 AI 归纳
- [x] 5.4 重构 `HomeDigestCard.vue`，实现结构化核心要点（TL;DR 要约与关键事实）提炼呈现，彻底告别原始流水账展示
- [x] 5.5 构建日期分割容器 `HomeDateSection.vue` 与分类专栏 `HomeCategorySection.vue`，实现「日期分割 -> 分类展示 -> 提炼卡片流」
- [x] 5.6 重构 `HomeView.vue` 整合多维层级，并更新 `home-view.spec.ts` 单元测试，确保全量测试与构建 100% 绿标通过

## 6. 彻底消除非手绘机械图标、突兀异色与顶栏对齐瑕疵

- [x] 6.1 修复 `AssistantPanel.vue` 顶栏生硬的机械 `<RobotOutlined />`，换用原创手绘 `AssistantSparkArt` 与主题微光背景；重构底部发送按钮，输入为空时静默融入背景（杜绝残余突兀紫色色块），并赋予原创手绘矢量发送飞翼图标
- [x] 6.2 修复 `ArticleList.vue` 来源胶囊（如“阮一峰的网络日志”）刺眼高饱和度蓝色与挤压折行缺陷，全面换用温润主题表面色 `bg-[var(--bg-surface-sunken)]` 与 `shrink-0 whitespace-nowrap` 防挤压规范
- [x] 6.3 严格杜绝在 AI 网关未就绪时使用 RSS 原文切片伪造 AI 简报：未接入大模型网关时明确提示「AI 简报服务暂不可用」并引导配置，AI 就绪后提供结构化深度总结与一键复制功能
- [x] 6.4 严格锁定 `HomeHeader.vue` 顶栏基准线高度为 `h-14` (56px) 单行紧凑排版，与左侧栏、文章阅读列及右侧助手顶栏底边 100% 水平对齐
- [x] 6.5 全套 75 项自动化单元测试全绿通过，生产构建 (`vue-tsc` 0 报错 + Vite bundle) 编译通过
