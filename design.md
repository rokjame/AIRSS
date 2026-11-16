# AIRSS 现代产品设计规范 (Design System Specification)

> 本规范基于现代 AI 与高质感 SaaS 界面（参考 SETO、AIKissfiy、Livo AI、Flux 等行业顶级产品）提炼而成，确立了以**灵动（Fluid）、现代（Contemporary）、呼吸感（Airy & Breathing）、高质感（Refined Craft）**为核心的视觉语言，旨在彻底摆脱传统生硬陈旧的设计感。
> 
> **核心原则**：所有新页面与组件必须严格遵循本文档所定义的色彩、字阶、间距、圆角与阴影规则，保证全系统设计体验的高度统一。

---

## 1. 配色规范 (Color Palette)

系统采用轻盈纯净的基底、层次丰富的墨色文字阶，搭配充满现代感的灵动主色与高辨识度辅助色，并支持深色模式。

### 1.1 主色 (Primary & Brand Color)
- **品牌核心主色**：`#6366f1` (Indigo 500)
- **主色渐变带 (Primary Gradient)**：`linear-gradient(135deg, #6366f1 0%, #8b5cf6 50%, #a855f7 100%)`
  - 应用：主 CTA 按钮、品牌徽标背景、核心高亮操作、流光胶囊。
- **悬停态 (Hover)**：`#4f46e5` (Indigo 600)
- **激活态 (Active)**：`#4338ca` (Indigo 700)
- **浅调主色表面 (Primary Tint / Light Glow)**：`#eef2ff` / `rgba(99, 102, 241, 0.08)`
  - 应用：激活项背景、轻量徽章、选中边框微光。

### 1.2 辅助色 (Secondary & Status Colors)
- **活力橙 (Energetic Orange)**：`#f97316` (Orange 500) / 渐变 `linear-gradient(135deg, #f97316 0%, #fb923c 100%)`
  - 应用：未读高光徽标、星标收藏、提示性通知。
- **极光绿 (Aurora Emerald)**：`#10b981` (Emerald 500) / `#059669`
  - 应用：在线状态、朗读播放中、任务成功反馈、正向增长。
- **幻影紫 (Phantom Purple)**：`#8b5cf6` (Purple 500) / `#a855f7`
  - 应用：AI 伴读能力、语义搜索、知识库智能洞察。
- **珊瑚粉 / 醒目标 (Coral Pink)**：`#fb7185` (Pink 400) / `#f43f5e` (Rose 500)
  - 应用：折扣/高亮促销标签、危险删除操作、报错提示。
- **电光蓝 (Electric Blue)**：`#1677ff` / `#3b82f6`
  - 应用：经典科技高亮、超链接、数据图表。

### 1.3 背景与表面色体系 (Backgrounds & Surfaces)
#### 浅色模式 (Light Mode)
- **全局画布背景 (App Canvas)**：`#f8fafc` (Slate 50) 
  - 辅以环境微光 (Ambient Radial Glow)：
    `radial-gradient(circle at 10% 10%, rgba(99, 102, 241, 0.04) 0%, transparent 40%), radial-gradient(circle at 90% 80%, rgba(249, 115, 22, 0.03) 0%, transparent 40%)`
- **悬浮卡片表面 (Surface Raised / Card)**：`#ffffff` (纯白，搭配多重软漫反射阴影)
- **毛玻璃浮动层 (Glass Surface)**：`rgba(255, 255, 255, 0.82)`，搭配 `backdrop-filter: blur(16px)`
- **次级沉入色 / 输入框背景 (Surface Sunken)**：`#f1f5f9` (Slate 100) 或 `#f4f6fb`
- **精细描边 (Hairline Border)**：`rgba(226, 232, 240, 0.8)` (`#e2e8f0`)
- **高亮卡片边框 (Border Highlight)**：`rgba(99, 102, 241, 0.2)`

#### 深色模式 (Dark Mode)
- **全局画布背景 (App Canvas)**：`#0b0f19` (星空墨黑，通透而不死黑)
- **悬浮卡片表面 (Surface Raised / Card)**：`#131b2e` (深海军蓝曜灰)
- **毛玻璃浮动层 (Glass Surface)**：`rgba(19, 27, 46, 0.82)`，搭配 `backdrop-filter: blur(16px)`
- **次级沉入色 (Surface Sunken)**：`#0e1524`
- **精细描边 (Hairline Border)**：`rgba(255, 255, 255, 0.08)`
- **高亮卡片边框 (Border Highlight)**：`rgba(139, 92, 246, 0.3)`

### 1.4 文字色体系 (Typography Colors)
#### 浅色模式 (Light Mode)
- **标题与强调文字 (Text Primary)**：`#0f172a` (Slate 900) —— 纯粹、高对比、现代感
- **正文与次级文字 (Text Secondary)**：`#334155` (Slate 700) —— 细腻柔和，长时间阅读不刺眼
- **辅助说明与元数据 (Text Muted)**：`#64748b` (Slate 500) —— 时间戳、未读小标记、来源
- **占位符与禁用文字 (Text Disabled)**：`#94a3b8` (Slate 400)

#### 深色模式 (Dark Mode)
- **标题与强调文字 (Text Primary)**：`#f8fafc` (Slate 50)
- **正文与次级文字 (Text Secondary)**：`#cbd5e1` (Slate 300)
- **辅助说明与元数据 (Text Muted)**：`#94a3b8` (Slate 400)
- **占位符与禁用文字 (Text Disabled)**：`#64748b` (Slate 500)

---

## 2. 字体与排版规范 (Typography)

告别生硬扁平的传统排版，建立节奏鲜明、高对比度的现代字阶梯队。

### 2.1 字体家族 (Font Stacks)
- **默认 UI 界面字体**：
  `"Plus Jakarta Sans", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei UI", sans-serif`
- **品牌 Display 标题字体**：
  `"Plus Jakarta Sans", "Outfit", -apple-system, "PingFang SC", "Microsoft YaHei UI", sans-serif`
- **代码与等宽字体 (Mono)**：
  `ui-monospace, "SFMono-Regular", "Cascadia Code", Menlo, Consolas, monospace`

### 2.2 字号、字重与行高层级表

| 层级名称 | 字号 (px / rem) | 字重 (Font Weight) | 行高 (Line Height) | 字间距 (Letter Spacing) | 典型应用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Hero / Display** | `36px` / `2.25rem` | 800 (Extrabold) | 1.15 | `-0.03em` | 欢迎页大标题、产品核心 Slogan |
| **H1 / Page Title** | `26px` / `1.625rem` | 700 (Bold) | 1.25 | `-0.02em` | 页面级主标题、文章详情主标题 |
| **H2 / Section Title**| `20px` / `1.25rem` | 700 (Bold) | 1.35 | `-0.01em` | 模块分区标题、列表分组栏 |
| **H3 / Card Title** | `15px` - `16px` / `1rem` | 600 (Semibold) | 1.45 | `0` | 卡片标题、文章列表主标题 |
| **Body / 正文阅读** | `14px` - `15px` / `0.9375rem`| 400 / 500 (Regular/Medium) | 1.6 - 1.7 | `0` | UI 文本、文章正文说明 |
| **Small / 辅助文本** | `12px` - `13px` / `0.8125rem`| 400 / 500 | 1.5 | `0` | 来源作者、时间、二级说明 |
| **Caption / 徽章** | `11px` - `12px` / `0.75rem` | 600 (Semibold) | 1.2 | `0.02em` | 胶囊徽章、计数角标、Tag |

### 2.3 排版优化特性
- 所有重要标题（`h1, h2, h3`）启用 `text-wrap: balance`，避免最后一行出现孤字。
- 所有长段落正文启用 `text-wrap: pretty`。
- 数字展示统一启用 `font-variant-numeric: tabular-nums` 对齐。

---

## 3. 间距与留白规范 (Spacing & Breathing Room)

呼吸感是现代 UI 的灵魂。摒弃传统老旧页面无间隙密集堆砌的作风，采用 4px/8px 体系，给予重要内容充足的呼吸空间。

### 3.1 基础间距阶梯 (Spacing Scale)
- **2xs (4px)**：元素内部极细微间距，如标签内图标与文字、微型圆点。
- **xs (8px)**：紧密元素间距，如输入框内 padding、按钮内图标间距、导航项之间。
- **sm (12px)**：常规小间隙，如紧凑卡片内边距、列表中各行间距。
- **md (16px)**：标准组件内边距（`p-4`），卡片与容器的日常边界。
- **lg (20px - 24px)**：现代卡片标准内边距（`p-5` / `p-6`），模块内部各功能区的分界。
- **xl (32px)**：大区块间距（`gap-8` / `p-8`），让视线在不同功能间自然缓冲。
- **2xl (48px - 64px)**：页面级首屏留白与空状态留白，建立崇高的空间感。

### 3.2 布局呼吸感准则
- **卡片不拥挤**：卡片内部必须保证至少 `20px`（`p-5`）的内边距，不可使用 `8px` 紧贴边界。
- **列表不窒息**：文章列表中每个项有独立的外边距或悬停卡片形态，并保持 `8px` 垂直距离。
- **留白即分组**：优先使用间距与留白表达亲疏关系（Proximity），而非四处套用生硬实心线。

---

## 4. 组件样式规则 (Components & Micro-Interactions)

### 4.1 圆角体系 (Border Radius)
- **全圆角药丸 (Pills / Badges)**：`rounded-full` (`9999px`)
  - 应用：操作按钮（Primary Button）、状态徽标、未读提示胶囊、切换滑块。
- **大圆角面板 (Feature & Main Cards)**：`rounded-2xl` (`16px` - `20px`)
  - 应用：主要内容卡片、弹窗、欢迎引导卡、对话框。
- **超大圆角视窗 (Hero Containers)**：`rounded-3xl` (`24px` - `28px`)
  - 应用：主工作区大背景框、移动端主卡片、登录视窗。
- **标准组件圆角 (Inputs & Buttons)**：`rounded-xl` (`12px`)
  - 应用：输入框、下拉框、次级按钮。

### 4.2 阴影与景深 (Shadows & Elevation)
拒绝无阴影的死板平面，也拒绝生硬浓黑的旧式投影。采用多层漫反射柔和光影：

- **基础沉浸阴影 (Elevation Low - 静态卡片)**：
  `box-shadow: 0 1px 3px 0 rgba(15, 23, 42, 0.03), 0 4px 12px -2px rgba(15, 23, 42, 0.04);`
- **悬浮与浮动面板 (Elevation Mid - 导航/浮层)**：
  `box-shadow: 0 10px 25px -5px rgba(15, 23, 42, 0.06), 0 8px 10px -6px rgba(15, 23, 42, 0.02);`
- **灵动悬停抬升阴影 (Elevation High - Hover Lift)**：
  `box-shadow: 0 20px 32px -8px rgba(99, 102, 241, 0.12), 0 8px 16px -4px rgba(15, 23, 42, 0.04);`
- **主按钮高光投影 (Primary Glow)**：
  `box-shadow: 0 4px 14px 0 rgba(99, 102, 241, 0.35);`

### 4.3 按钮规范 (Buttons)
1. **主要按钮 (Primary CTA)**:
   - 背景：`bg-gradient-to-r from-indigo-600 via-indigo-600 to-violet-600`
   - 形状：`rounded-full` 或 `rounded-xl`
   - 文字：白色，字重 600，字号 13-14px
   - 投影：`shadow-md shadow-indigo-500/20`
   - 悬停：`hover:-translate-y-0.5 hover:shadow-lg hover:shadow-indigo-500/30 active:translate-y-0`
2. **次要按钮 (Secondary Outline / Ghost)**:
   - 背景：`bg-white dark:bg-slate-800`
   - 边框：`1px solid rgba(226, 232, 240, 0.9)`
   - 文字：`text-slate-700 dark:text-slate-200`，字重 500
   - 悬停：`hover:bg-slate-50 hover:border-indigo-300 hover:text-indigo-600`
3. **图标按钮 (Icon Buttons)**:
   - 尺寸：32px - 36px 正方形，`rounded-xl`
   - 悬停：背景轻量沉入底色，图标平滑变色。

### 4.4 导航栏规范 (Navigation / Sidebar)
- **品牌 Logo 区**：包含灵动流光图标与典雅 Typography 字标，高度统一 56px - 64px。
- **导航项状态**：
  - 默认态：`text-slate-600 hover:text-slate-900 hover:bg-slate-100/70 rounded-xl`
  - 激活态：`bg-white dark:bg-slate-800 text-indigo-600 dark:text-indigo-400 font-semibold shadow-xs border border-slate-200/50`
  - 徽章：未读角标以橘橙色/靛紫色胶囊高亮显示。
- **底部用户信息**：卡片式收纳，配备头像微光环、身份 Tag 与设置触发器。

### 4.5 卡片规范 (Cards & Containers)
- 纯白（或深色深海军蓝）表面，四周带有 `1px` 极细微半透明边缘描边。
- 悬停时带有轻微物理位移反馈（`-translate-y-0.5` 或 `-translate-y-1`）与多层软阴影扩散。
- 内部采用明确的标题区、内容区与底部操作区，区分层级。

---

## 5. 整体布局组织 (Layout Structure)

参考业界顶级设计（如 SETO AI 工作区、Livo 交互页）：
1. **整体框架**：采用三栏或双栏流体自适应视窗，大画布背景搭配环境微光晕。
2. **工作区欢迎状态 (Welcome & Explore)**：
   - 不再展现空荡落寞的空白页。
   - 呈现**「灵动立体星标 + 醒目欢迎语 + 3 张现代化引导卡片（例如今日速览、AI 语义智库、智能订阅管理）」**的排版组织。
3. **内容阅读器**：
   - 顶部悬浮毛玻璃胶囊工具栏（集约化 AI 摘要、全文翻译、朗读播放）。
   - 正文容器控制在 68ch - 72ch 最佳阅读宽度，两侧留白舒展自然。
4. **登录与认证页**：
   - 采用悬浮高质感磨砂卡片居中或双栏排版，带弥散光晕底衬与现代交互反馈。

---

## 6. 开发规范检查清单 (Developer Checklist)

在实现任何新页面时，请先对照以下检查点：
- [ ] 是否使用了 `#6366f1` / 渐变色作为主要视觉基准？
- [ ] 背景是否采用了具有现代呼吸感的 `#f8fafc` 搭配环境微光，而非沉闷无质感的单一灰色？
- [ ] 卡片是否有适度的 `rounded-2xl` 圆角和多层 diffuse 漫反射阴影？
- [ ] 按钮是否具备悬停上浮微动效与轻投影（禁止死板矩形灰边框按钮）？
- [ ] 间距是否充分开阔？标题与卡片内边距是否达到 20px 以上？
- [ ] 状态徽标是否采用了圆润饱满的胶囊徽章（`rounded-full`）？
- [ ] 空状态是否提供了富有启发性的引导卡片或灵动图标？
