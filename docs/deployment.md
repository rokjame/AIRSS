# 部署与配置

单实例自部署。所有数据在一个 SQLite 文件里，容器内唯一可写目录是 `/data`。

## 1. 启动

```bash
docker compose up -d --build
```

首次启动后打开 `http://<宿主地址>:8080`，页面会引导创建管理员账号——**第一个注册的账号自动成为管理员**，之后注册入口默认开放，可在「我的 → 注册开关」里关掉。

不等价于 compose 的手工命令：

```bash
docker build -t airss:latest .
docker run -d --name airss \
  -p 8080:8080 \
  -v airss-data:/data \
  --restart unless-stopped \
  airss:latest
```

验证：

```bash
curl -fsS http://127.0.0.1:8080/healthz
# {"status":"ok","instance":"AIRSS","schema_version":4}
```

`schema_version` 是数据库结构版本。升级镜像后它会自动前进，不需要手工执行迁移。

## 2. 数据卷

容器内 `/data` 必须是**本地文件系统**上的持久卷：

- 命名卷（compose 里的 `airss-data`）或宿主机目录绑定都可以。
- **不能放在 NFS、SMB/CIFS 或任何网络文件系统上。** SQLite 的 WAL 模式依赖 `-shm` 文件的共享内存映射，网络文件系统不保证这种语义，表现为启动时报 `disk I/O error`，或者更糟——数据静默损坏。

`/data` 下的内容：

| 路径 | 说明 |
| --- | --- |
| `airss.db` | 主数据库（含 `-wal`、`-shm` 两个伴生文件） |
| `uploads/` | 知识库上传的原始文件 |
| `*_key` | 加密密钥，用于保存 AI 的 API Key |

**这个目录等同于账号、文章、知识库的全部内容，请纳入备份。**

## 3. 备份

不要用 `cp` 直接复制 `airss.db`：拷贝过程中写入仍在继续，拿到的可能是半截事务。用 SQLite 自己的导出一致快照：

```bash
docker compose exec airss \
  python -c "import sqlite3; sqlite3.connect('/data/airss.db').execute(\"VACUUM INTO '/data/backup.db'\")"

docker compose cp airss:/data/backup.db ./airss-backup-$(date +%F).db
```

`VACUUM INTO` 不会阻塞读取，也不会被写入阻塞；导出的文件是完整独立的一份，可以直接用 `sqlite3` 打开检查。

恢复：停容器 → 用备份文件覆盖 `/data/airss.db` 并删掉 `airss.db-wal`、`airss.db-shm` → 启动。

## 4. 反向代理

两件事必须处理：

**SSE 不能缓冲。** AI 摘要与问答的流式接口用 `text/event-stream`，代理默认会攒够缓冲区才转发，用户看到的是长时间空白后一次性刷出全文。Nginx：

```nginx
location /api/ai/ {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 300s;
}
```

**Cookie 与协议要一致。** 代理终止 TLS 时：

- 保留 `AIRSS_COOKIE_SECURE=true`（默认）
- 透传 `X-Forwarded-Proto: https`
- 保留 `AIRSS_BEHIND_PROXY=true`（默认）

漏掉 `X-Forwarded-Proto` 的后果是登录接口返回 200 但会话 Cookie 不被浏览器保存，表现为"登录成功又立刻跳回登录页"。

以纯 HTTP 直接暴露（例如只在内网）时设 `AIRSS_COOKIE_SECURE=false`，否则浏览器不会在明文连接上回传 Cookie。

**长连接超时。** 若代理有 `proxy_read_timeout`，请给 AI 路由留到 300 秒以上；其它接口几秒即可。

## 5. AI 配置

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

- `provider`：`openai_compatible`（含 DeepSeek、Moonshot、自建 vLLM 等）或 `anthropic`。
- `models.embedding` 留空则语义检索、知识库检索与问答不可用，摘要与翻译仍可用。Anthropic 没有 embedding 接口，选它时该项自动失效。
- `monthly_budget_micros` 是月度预算，单位是**百万分之一美元**（`10_000_000` = $10）。超出后所有生成类调用直接返回预算不足，不再发请求。
- API Key 写进数据库前会用 `/data` 下的密钥文件加密，接口返回的是掩码形式。

保存后点「测试连接」确认可用：

```bash
curl -X POST http://127.0.0.1:8080/api/admin/ai/test -b cookies.txt
```

不配 AI 时其余功能完全可用，只是摘要、翻译、语义检索、知识库检索与问答不可用——界面上会给出明确提示，不会报错。

## 6. 抓取与刷新

- 巡检每 30 秒跑一次，看哪些源到了 `next_refresh_at`。
- 刷新间隔按源最近 30 天的发布频率自适应：中位间隔的一半，夹在 5 分钟到 24 小时之间；样本不足 5 篇时用 30 分钟。
- 连续失败进入退避：前两次不推迟，第 3 次起 30 分钟，之后每次翻倍，封顶 6 小时。成功一次即清零。
- 单源单次抓取有体积（8MB）、单次读（30 秒）、总时长（60 秒）三重上限；重定向逐跳做 SSRF 校验。
- 抓取内网与保留地址、非 80/443/8080/8443 端口会被拒绝，错误写进源的 `last_error`。

手工触发一次：界面上源右侧的「抓取」，或

```bash
curl -X POST http://127.0.0.1:8080/api/feeds/1/refresh -b cookies.txt
```

## 7. 运行约束

- **只能单进程。** 调度器、写连接、抓取队列都是进程内状态。`--workers` 大于 1 会让每个进程各抓一遍源并争抢同一个数据库文件。镜像 `CMD` 已写死 `--workers 1`；`WEB_CONCURRENCY` 不为 1 时启动直接退出。
- **停止要走优雅退出。** `docker compose stop` 会先停调度器，再等最多 20 秒让在途抓取写完，最后关连接触发 WAL checkpoint。总超时由 `AIRSS_SHUTDOWN_TIMEOUT`（默认 25 秒）控制，compose 里的 `stop_grace_period` 是 30 秒，留了余量。`docker kill` 会跳过这些步骤，留下 `-wal` 文件——重启能自动重放，只是启动变慢。
- **文件权限。** 容器以 `10001:10001` 运行。绑定的宿主机目录需要让这个 uid 可写。
- **健康检查。** 镜像自带 `HEALTHCHECK`，请求 `/healthz`；compose 也可据此判断容器是否就绪。

## 8. 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AIRSS_DATA_DIR` | 必填 | 数据目录，容器内为 `/data` |
| `AIRSS_PORT` | `8080` | 监听端口 |
| `AIRSS_HOST` | `0.0.0.0` | 监听地址 |
| `AIRSS_INSTANCE_NAME` | `AIRSS` | 页面标题与健康检查里显示的实例名 |
| `AIRSS_LOG_LEVEL` | `info` | `debug`/`info`/`warning`/`error` |
| `AIRSS_SESSION_TTL_DAYS` | `30` | 会话有效期（1–365） |
| `AIRSS_COOKIE_SECURE` | `true` | 会话 Cookie 是否带 `Secure` |
| `AIRSS_BEHIND_PROXY` | `true` | 是否信 `X-Forwarded-Proto` |
| `AIRSS_FETCH_CONCURRENCY` | `5` | 并发抓取数（1–32） |
| `AIRSS_STATIC_DIR` | 自动查找 | 前端产物目录 |
| `AIRSS_SHUTDOWN_TIMEOUT` | `25` | 优雅退出总超时（秒） |
| `AIRSS_ALLOW_FAKE_IP` | `1` | 放行 Clash/TUN 的 Fake-IP 网段（`198.18.0.0/15`、`2001:2::/48`） |
| `AIRSS_ALLOW_PRIVATE_NETWORKS` | `0` | 允许抓取内网地址；开启后端口白名单（80/443/8080/8443）同时失效 |

`AIRSS_ALLOW_PRIVATE_NETWORKS=1` 意味着服务端可以请求任意内网地址，只在完全信任所有能加源的人时才开——否则等于把内网暴露给他们。

解析顺序：命令行参数 > 环境变量 > 默认值。缺失 `AIRSS_DATA_DIR` 时进程直接退出并提示。
