<div align="center">

<img src="airss/static/icon-192.png" width="88" alt="AIRSS">

# AIRSS

**一个把阅读还给内容的阅读器。**

自部署的多用户 RSS 服务：公共源池 + 每人私有源，正文抽取、语义检索、知识库问答与八套 AI 分析视角，全部长在同一个工作台里。

[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Docker](https://img.shields.io/badge/Docker-单镜像-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![PWA](https://img.shields.io/badge/PWA-可离线-5A0FC8?logo=pwa&logoColor=white)](frontend/public/manifest.webmanifest)

[特性](#特性) · [界面](#界面) · [架构](#架构) · [AI 能力](#ai-能力) · [快速开始](#快速开始) · [部署](#部署) · [工程取舍](#工程取舍)

</div>

---

## 这是什么

大多数 RSS 阅读器的终点是「把未读清零」。AIRSS 在清零之后还有第二步：让读过的东西还能被找回来、被追问、被串成线索。

它是一台**阅读仪器**：左侧导航与源树，中间文章列表，右侧正文，第四栏是 AI 助手。四栏宽度可拖拽，尺寸记在本地，刷新后原样回来。桌面端是工作台，窄屏退化成单栏 + 抽屉，同一份代码跑在浏览器与安装到桌面的 PWA 里。

### 技术底座

| 层   | 选型                                  |
| --- | ----------------------------------- |
| 后端  | Python 3.13 · FastAPI · uvicorn     |
| 存储  | SQLite（WAL）· 单文件 · 20 张表            |
| 前端  | Vue 3.5 · Vite 8 · TypeScript 5.9   |
| 样式  | Tailwind CSS 4 ·                    |
| 状态  | Pinia · vue-router · ant-design-vue |

## 界面

<div align="center">
<img src="docs/images/desktop.png" width="100%" alt="AIRSS 桌面端四栏工作台">
<sub>四栏工作台：源树 · 文章列表 · 正文 · AI 助手（当前文章 / 知识库 / 批量分析 三种上下文）</sub>
</div>

<br>

<table>
<tr>
<td width="62%"><img src="docs/images/reader.png" width="100%" alt="阅读区"></td>
<td width="38%"><img src="docs/images/mobile.png" width="100%" alt="移动端"></td>
</tr>
<tr>
<td><sub>正文按 68ch 行宽排版，行高 1.75；引用、小标题与行内代码各有独立的层级</sub></td>
<td><sub>窄屏单栏阅读 + 悬浮工具栏，安装为 PWA 后可离线读已缓存正文</sub></td>
</tr>
</table>

界面上不出现仪表盘式的数据装饰：**文字是主角，外壳退到背景**。层级靠字号、字重与留白建立，不靠彩色卡片和光晕。深色模式、跟随系统、减弱动效、强调色、玻璃强度、正文字号与行距都是用户偏好并持久化。

---

## 特性

### 采集

- **贴一个网站首页就能订阅**：四级线索依次尝试——本身就是源、`<link rel="alternate">`、常见固定路径、页面内友链；每一级都真的解析一次才算命中
- **三种源类型**：RSS / Atom；CSS 选择器规则源（标题 / 链接 / 时间 / 摘要 四个字段）；管理员放在数据目录里的外部脚本源
- 公共源目录（管理员上架 / 下架）与每人私有源，归属在数据库层用 `CHECK` 约束绑定
- OPML 导入导出、分类树、拖拽排序、单源手动刷新、错误回写 `last_error`
- 重复文章按 `unique_id` + `content_hash` 去重

### 阅读

- 未读 / 全部 / 收藏 / 稍后读四态筛选，源级与分类级未读角标，每 5 秒按变更序列号失效重取
- 正文抽取走「选择器打分」主路径，`readability` 兜底；抽不到就降级到**原网页模式**：服务端取回、彻底消毒、用 CSP 关死脚本后交给 `iframe`
- 图片防盗链破了就自动走 `/api/media/proxy`，由服务端抓一次并落盘；灯箱、视频（hls.js）、音频
- **简繁无缝转换**：基于 OpenCC 规范映射，穿透 HTML 标签安全转换，列表与正文同步
- **微墨渲染**：动态扫描 `font-weight ≥ 600` 的元素并豁免增浓，避免已加粗的字形再叠墨导致的笔画膨胀
- 浏览器 TTS 朗读（多档语速循环）、阅读进度、悬停预取、正文缓存

### AI

- 流式摘要、全文翻译、单篇问答、**知识库问答（引用可回跳到原文段落并闪烁定位）**、批量分析任务
- 自动打标签、标题自动翻译，均可在设置里单独关掉
- 八套内置分析 SKILL，按数据形态切换视角、输出契约与防幻觉边界（见 [AI 能力](#ai-能力)）
- 多供应商、月度预算上限、用量报表、结果缓存、API Key 落库前加密

### 检索

- 语义搜索：float32 BLOB + numpy 余弦，10 万篇内保持 50–150ms
- 关键词搜索与命中高亮（`<mark>` 由 Vue 生成，用户输入永远只是文本节点）
- 相关文章、实体抽取与**实体时间线**、事件聚合

### 知识库

- 上传 TXT / MD / PDF（PDF 在子进程解析，带 magic 校验与体积上限），或把一篇文章一键入库
- 分块 → 向量 → 混合检索 → 带引用的回答

### 自动化

- 规则引擎：按条件自动打状态，**每条规则属于一个用户**（同源被多人订阅时互不污染），且**只应用第一条命中**——多条动作互相打架时，用户至少能靠排序预测结果
- 清理任务：数据保留策略的预览与执行
- 通知中心只收录「没人主动触发、却影响到了你」的事件

### 管理

- 多用户与角色（admin / member）、首个管理员走 setup 流程、注册开关
- AI 供应商与模型配置、连通性测试
- 公共源目录上架下架、用量与事件报表、全局未读计数重算

---

## 架构

单进程承担 HTTP、调度、抓取、AI 管线与知识库检索；SQLite 既是存储也是任务状态的唯一真相。

```mermaid
graph TB
    subgraph browser["浏览器"]
        SPA["Vue 3 SPA<br/>Pinia · Tailwind · PWA"]
        SW["Service Worker<br/>离线缓存"]
    end

    subgraph app["FastAPI（单进程 · workers=1）"]
        API["REST + SSE<br/>103 个端点"]
        AUTH["会话鉴权<br/>角色 · Cookie"]
        SCHED["调度器<br/>30s 巡检"]
        QUEUE["抓取队列<br/>并发 5"]
        PIPE["AI 管线<br/>向量 · 标签 · 标题"]
        KBS["知识库<br/>分块 · 检索"]
    end

    subgraph data["数据层"]
        DB[("SQLite WAL<br/>20 张表")]
        FILES["数据目录<br/>uploads · scripts · media · 密钥"]
    end

    SOURCE["源站<br/>RSS / 网页 / 脚本"]
    LLM["模型服务<br/>OpenAI 兼容 / Anthropic"]

    SPA --> API
    SW --- SPA
    API --> AUTH
    AUTH --> DB
    API --> KBS
    KBS --> DB
    API --> FILES
    SCHED --> QUEUE
    QUEUE --> SOURCE
    QUEUE --> DB
    QUEUE --> PIPE
    PIPE --> LLM
    PIPE --> DB
    KBS --> LLM
```

### 一次抓取到一次追问

```mermaid
sequenceDiagram
    autonumber
    participant U as 浏览器
    participant A as FastAPI
    participant S as 调度器
    participant F as 抓取器
    participant D as SQLite
    participant M as 模型服务

    S->>D: 查 next_refresh_at 到期的源
    S->>F: 入队（并发上限 5）
    F->>F: 逐跳 SSRF 校验 · 8MB / 30s / 60s 限额
    F->>D: 事务内写入文章，按 unique_id 去重
    F->>F: 正文抽取（打分 → readability 兜底）
    D-->>A: 变更序列号 +1
    A-->>U: 5s 轮询拿到新列表

    Note over F,M: 抓取事务结束后，才跑三条查缺口式管线
    F->>M: 向量（批量 16 篇）· 标签 · 标题翻译
    M-->>D: article_vectors / article_tags

    U->>A: POST .../ask/stream
    A->>M: 流式请求（SSE，15s 心跳）
    M-->>A: token 流
    A-->>U: token 流 + 引用位置
```

三条 AI 管线都在**抓取事务之后**、以「查缺口」的方式补跑，而不是在事务里同步执行：

- 抽不到标签不该让文章入库失败，向量服务超时也不该让源被记一次抓取失败——失败语义不同，放一起会互相污染
- 不维护「待处理队列」表：队列表在进程被杀时会留下认领未完成的行，要额外的租约与超时；而「缺就是没做」是幂等的，重启后自然从缺口继续

### 什么时候抓下一次

```mermaid
stateDiagram-v2
    state "抓取" as FETCH
    state "自适应间隔" as INTERVAL
    state "退避等待" as BACKOFF

    [*] --> FETCH
    FETCH --> INTERVAL: 成功
    FETCH --> BACKOFF: 失败
    BACKOFF --> FETCH: 到期重试
    INTERVAL --> FETCH: next_refresh_at 到期

    note right of INTERVAL
        最近 30 天发布频率的中位间隔的一半
        夹在 5 分钟 ~ 24 小时
        样本不足 5 篇时用 30 分钟
    end note

    note right of BACKOFF
        第 1–2 次失败不推迟（瞬时抖动重试通常就好）
        第 3 次起 30 分钟，之后每次翻倍
        封顶 6 小时；成功一次即清零
    end note
```

启动时按 5 分钟窗口错峰，避免重启瞬间全体源同时开火。

### 语义检索

```mermaid
flowchart LR
    Q["查询文本"] --> EMB["embedding 模型"]
    EMB --> QV["float32 向量"]

    IDX["入库后查缺口补跑"] --> BLOB["float32 BLOB<br/>6MB / 万篇"]
    BLOB --> MAT["np.frombuffer 零拷贝"]
    QV --> DOT["矩阵乘 (N,1536)·(1536,)"]
    MAT --> DOT
    DOT --> RANK["余弦 ≥ 0.3 排序"]
    RANK --> OUT["语义结果 + 相关文章"]
```

两处刻意的选择：

- **存 BLOB 而非 JSON 数组**——1 万篇 × 1536 维的 JSON 文本约 60MB、解析要几百毫秒；`float32.tobytes()` 只要 6MB，`np.frombuffer` 是零拷贝。在检索路径上这是 300ms 与 80ms 的差别
- **暴力算而非上近似索引**——个人实例 10 万篇以内，一次矩阵乘 50–150ms。HNSW 之类要引入 C 扩展依赖、处理索引持久化与删除，在 10 万以下收益不明显，还牺牲召回率。撑不住了再换，那时数据分布也清楚了

### 数据模型

```mermaid
erDiagram
    users ||--o{ sessions : "会话"
    users ||--o{ subscriptions : "订阅"
    users ||--o{ user_article_state : "已读收藏"
    users ||--o{ rules : "规则"
    users ||--o{ documents : "知识库"
    users ||--o{ ai_usage : "用量"
    users ||--o{ reading_events : "阅读事件"

    feeds ||--o{ subscriptions : "被订阅"
    feeds ||--o{ articles : "产出"

    articles ||--o| article_contents : "正文"
    articles ||--o| article_vectors : "向量"
    articles ||--o{ user_article_state : "状态"
    articles ||--o{ article_tags : "标签"
    articles ||--o{ article_entities : "提及"

    entities ||--o{ article_entities : "实体"
    documents ||--o{ document_chunks : "分块"
```

时间统一存 `TEXT`（UTC、微秒、`Z` 后缀）——字符串排序即时间排序，索引可以直接服务 `ORDER BY`。布尔统一 `INTEGER 0/1`。迁移是纯 SQL 整段提交，脚本只追加不修改。

---

## AI 能力

### 供应商与开关

| 供应商                 | 说明                                                |
| ------------------- | ------------------------------------------------- |
| `openai_compatible` | 任何 OpenAI 兼容端点：OpenAI、DeepSeek、Moonshot、自建 vLLM 等 |
| `anthropic`         | Anthropic Messages API                            |

六种独立能力各有开关：`summary`、`translate`、`chat`、`batch`、`tagging`、`embedding`。

- `models.embedding` 留空 → 语义检索、知识库检索与问答不可用，摘要与翻译照常
- Anthropic 没有 embedding 接口，选它时该项自动失效
- `monthly_budget_micros` 是月度预算（百万分之一美元，`10_000_000` = $10），超出后生成类调用直接返回预算不足、不再发请求
- API Key 落库前用 `/data` 下的密钥文件加密，接口只返回掩码
- **不配 AI 时其余功能完全可用**，界面给出明确提示而不是报错

### 八套分析视角

每个 SKILL 定义一类数据形态的分析视角、输出契约、防幻觉边界与 Markdown 排版规范，前后端共用同一份注册表。

| SKILL                | 名称    | 典型用途       |
| -------------------- | ----- | ---------- |
| `general_reading`    | 通用精读  | 结构梳理、论点提取  |
| `news_briefing`      | 快讯与政策 | 时效事件、政策口径  |
| `financial_macro`    | 财经投研  | 数据与口径、多空对照 |
| `tech_deep_dive`     | 技术架构  | 方案权衡、实现细节  |
| `academic_research`  | 论文研读  | 方法、实验、局限   |
| `opinion_factcheck`  | 观点核查  | 事实与立场分离    |
| `batch_intelligence` | 情报聚合  | 多篇横向归并     |
| `kb_evidence_audit`  | 知识库循证 | 只依据库内证据作答  |

助手面板有三种上下文：**当前文章**（以本篇为唯一信源）、**知识库**（跨文档检索 + 引用回链）、**批量分析**（选中多篇横向比较）。三种都走 SSE 流式输出。

### 引用回链

知识库回答里的每个引用带文档、分段与位置信息。点击后滚动到原文段落并闪烁定位——回答里的证据能被当场核对，而不是一句「根据相关资料」。

### 关于流式输出

用 SSE 而不是 WebSocket：这里只有服务端 → 客户端的单向流，WebSocket 要额外处理握手、心跳与断线重连。三件必须做对的事：

1. **每 15 秒发一行注释心跳**——中间代理与移动运营商常在 60 秒空闲后掐断连接
2. **响应头带 `X-Accel-Buffering: no`**——nginx 默认缓冲响应体，不关掉用户会看到「转圈很久然后一次性刷出全文」
3. **客户端断开要能感知**——生成器被取消时停掉上游请求，不然用户划走页面，服务端还在为它烧 token

---

## 快速开始

### 后端

环境用 conda 提供的解释器，依赖一律走 pip（本地与容器共用同一份 `requirements.txt`）。

```bash
conda create -n airss python=3.13 -y
conda activate airss
pip install -r requirements-dev.txt
```

启动：

```bash
AIRSS_DATA_DIR=./data python -m uvicorn airss.main:app --host 127.0.0.1 --port 8080
```

`GET /healthz` 应返回：

```json
{"status": "ok", "instance": "AIRSS", "schema_version": 4}
```

也可以走命令行入口（参数与环境变量等价，命令行优先）：

```bash
python -m airss.main --data-dir ./data --port 8080 --log-level debug
```

### 前端

```bash
cd frontend
npm ci
npm run dev          # 开发服务器 http://127.0.0.1:5173，/api 代理到 8080
```

构建产物由后端在 `/` 同源托管：

```bash
npm run build        # 产出 frontend/dist，后端启动时自动查找
```

未构建时后端 `/` 返回 503 并提示构建命令，接口仍可用。

### 容器

```bash
docker compose up -d --build
```

服务监听 `8080`，数据保存在命名卷 `airss-data`，映射到容器内 `/data`。

---

## 配置

### AI 服务

在「我的 → AI 服务」里填，或直接调接口（需要管理员）：

```bash
curl -X PUT http://127.0.0.1:8080/api/admin/ai/config \
  -H 'Content-Type: application/json' \
  -b cookies.txt \
  -d '{
    "provider": "openai_compatible",
    "base_url": "https://api.openai.com/v1",
    "api_key": "sk-...",
    "models": {"default": "gpt-4o-mini", "embedding": "text-embedding-3-small"},
    "monthly_budget_micros": 10000000
  }'
```

保存后测一次连通性：

```bash
curl -X POST http://127.0.0.1:8080/api/admin/ai/test -b cookies.txt
```

### 环境变量

| 变量                        | 默认        | 说明                            |
| ------------------------- | --------- | ----------------------------- |
| `AIRSS_DATA_DIR`          | 必填        | 数据目录，容器内为 `/data`             |
| `AIRSS_PORT`              | `8080`    | 监听端口                          |
| `AIRSS_HOST`              | `0.0.0.0` | 监听地址                          |
| `AIRSS_INSTANCE_NAME`     | `AIRSS`   | 实例显示名                         |
| `AIRSS_LOG_LEVEL`         | `info`    | 日志级别                          |
| `AIRSS_SESSION_TTL_DAYS`  | `30`      | 会话有效期                         |
| `AIRSS_COOKIE_SECURE`     | `true`    | 会话 Cookie 是否带 `Secure`        |
| `AIRSS_BEHIND_PROXY`      | `true`    | 是否信任反向代理的 `X-Forwarded-Proto` |
| `AIRSS_FETCH_CONCURRENCY` | `5`       | 同时进行的抓取数（1–32）                |
| `AIRSS_SHUTDOWN_TIMEOUT`  | `25`      | 收到 SIGTERM 后最长收尾秒数            |
| `AIRSS_STATIC_DIR`        | 自动查找      | 前端产物目录                        |

解析顺序：**命令行参数 > 环境变量（`AIRSS_` 前缀）> 默认值**。缺失必需项时进程以非零码退出，错误信息会点名具体变量。

---

## 部署

```bash
docker build -t airss:latest .
docker run -d --name airss \
  -p 8080:8080 \
  -v airss-data:/data \
  --restart unless-stopped \
  airss:latest
```

镜像以固定 uid/gid `10001:10001` 运行，多阶段构建只把前端产物拷进运行时层，容器内不装 Node。

### 五条硬约束

| 约束              | 原因                                                                                                  | 做法                                                                      |
| --------------- | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| **数据卷落在本地文件系统** | WAL 依赖 `-shm` 的内存映射，放 NFS/SMB 上会报 `disk I/O error` 或静默损坏                                            | 用本地盘或命名卷                                                                |
| **备份不要 `cp`**   | 直接复制可能拿到不一致的快照                                                                                      | `sqlite3 airss.db "VACUUM INTO '/备份路径/airss.db'"`                       |
| **只能单进程**       | 调度器与写连接都是进程内状态，多 worker 会各抓一遍源并争抢同一个数据库文件                                                           | 镜像 `CMD` 写死 `--workers 1`；`WEB_CONCURRENCY` 非 1 时启动直接退出                 |
| **反向代理两处配置**    | SSE 需要 `proxy_buffering off`；代理终止 TLS 时要透传 `X-Forwarded-Proto` 并保留 `COOKIE_SECURE=true`，否则登录成功后立刻掉线 | 见 [`docs/deployment.md`](docs/deployment.md)                            |
| **停止走优雅退出**     | 强制 `docker kill` 会跳过收尾并留下 `-wal` 文件                                                                 | 停调度器 → 等在途抓取（≤20s）→ 关写连接触发 WAL checkpoint，由 `AIRSS_SHUTDOWN_TIMEOUT` 控制 |

更细的说明（备份与恢复步骤、nginx 片段、AI 配置示例、抓取与退款策略）见 [`docs/deployment.md`](docs/deployment.md)。

### 抓取边界

- 单源单次：体积 8MB、单次读 30 秒、总时长 60 秒三重上限
- 重定向逐跳做 SSRF 校验；内网与保留地址、非 80/443/8080/8443 端口一律拒绝，错误写进源的 `last_error`
- 外部脚本源只能落在 `<data_dir>/scripts/` 内（存相对名，二次比对前缀，挡 `../` 与符号链接），解释器由扩展名决定，环境变量只透传最小集合

---

## 项目结构

```
airss/
├── api/         17 个路由模块：文章、订阅、AI、知识库、检索、规则、媒体、存储、通知、管理
├── ai/          多供应商客户端、流式、SKILL 注册表、引用、批量任务、用量、缓存、密钥
├── auth/        会话、口令、角色
├── config/      配置解析与校验
├── feed/        抓取（fetch/queue/scheduler）、发现、正文化、选择器源、脚本源、SSRF、媒体、退避
├── job/         长任务状态
├── kb/          上传、解析、分块、检索
├── opml/        OPML 解析、导入、导出
├── reader/      文章查询、状态、订阅树、规则、可见性、统计、变更序列
├── search/      向量索引、余弦检索、增强、相关、实体、事件
├── store/       数据库、迁移、schema、时钟、设置
├── static/      前端构建产物与图标
├── lifecycle.py 启动装配与优雅退出
└── main.py      应用组装：配置 → 存储 → 调度 → FastAPI

frontend/src/
├── views/       文章台、阅读、订阅、AI 工作台、规则、统计、设置、用户管理、登录
├── components/  列表、正文、工具栏、助手面板、通知中心、分类树、分栏拖拽、主题抽屉
├── stores/      assistant · feed · session · settings · theme · ui
├── design/      设计令牌
└── utils/       简繁转换、微墨渲染、图片代理、命中高亮、预取、正文缓存、拖拽树
```

### 测试

```bash
python -m pytest            # 后端
cd frontend && npm test     # 前端（vitest + jsdom）
```

---

## 工程取舍

这个项目里值得一看的不是功能列表，而是那些「本可以糊过去、但选了更贵做法」的地方。以下每一条都写在对应模块的文件头里。

| 场景      | 选择                                  | 理由                                                       |
| ------- | ----------------------------------- | -------------------------------------------------------- |
| 向量存储格式  | `float32` BLOB                      | 比 JSON 文本小一个数量级，`np.frombuffer` 零拷贝；万篇级检索从 300ms 降到 80ms |
| 向量检索    | numpy 暴力余弦                          | 10 万以内 50–150ms，近似索引的 C 扩展、索引持久化与召回损失都不划算                |
| AI 管线调度 | 「查缺口」而非队列表                          | 幂等、无租约、无恢复逻辑；进程被杀也只是重算一次，缓存挡住重复花费                        |
| 管线失败语义  | 不回滚入库                               | 先能读是主线，标签与向量是增强；两者失败原因不同，不该互相连坐                          |
| 规则引擎    | 只应用第一条命中                            | 多条动作会互相打架（一条收藏、一条取消收藏），取第一条至少可预测                         |
| 规则归属    | 按用户隔离                               | 同一源被多人订阅时，A 的规则不该影响 B 的未读角标                              |
| 原网页模式   | 服务端取回 + 全量消毒 + `default-src 'none'` | 同源 httpOnly cookie 下执行第三方脚本，等于把整份 API 交出去                |
| 选择器源    | 只 CSS + `@attr`，不支持任意 XPath         | 任意 XPath 的 `document()` 是外部实体入口；CSS 覆盖四个字段已足够            |
| 脚本源     | 目录内 + 扩展名决定解释器 + 最小环境               | 唯一的代码执行入口，边界写死在一处才好审                                     |
| 实时刷新    | 5s 变更序列号轮询                          | 比长连接简单，失效粒度精确到「有没有新东西」                                   |
| 流式输出    | SSE 而非 WebSocket                    | 单向流 + 浏览器原生重连，代理侧只需关缓冲                                   |
| 进程模型    | 单进程                                 | 调度器与写连接是进程内状态；多 worker 会重复抓取并争抢同一文件                      |
| 时间存储    | `TEXT` UTC 微秒 `Z`                   | 字符串排序即时间排序，索引可直接服务 `ORDER BY`                            |
| 正文渲染    | 微墨渲染 + 动态粗体豁免                       | 静态选择器会漏掉 `<th>`、行内 `font-weight:600` 与可变字体，叠墨后笔画膨胀       |

---

## 文档

| 文件                                         | 内容                            |
| ------------------------------------------ | ----------------------------- |
| [`PRODUCT.md`](PRODUCT.md)                 | 产品事实：平台、角色、核心流程、边界            |
| [`design.md`](design.md)                   | 设计规范：色彩、字阶、间距、圆角、阴影、组件        |
| [`docs/deployment.md`](docs/deployment.md) | 部署细节：数据卷、备份恢复、反代片段、AI 配置、抓取策略 |
| [`openspec/`](openspec)                    | 变更提案与规格（delta spec）           |

---

<div align="center">
<sub>规则引擎与源发现的设计参考了 <a href="https://github.com/DevXDojo/MrRSS">MrRSS</a>、<a href="https://freshrss.org/">FreshRSS</a> 与 <a href="https://github.com/yang991178/fluent-reader">Fluent Reader</a> 的公开实现。</sub>
</div>
