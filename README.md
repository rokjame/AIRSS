# AIRSS

自部署的多用户 RSS 阅读服务：公共源池 + 每人私有源，带 AI 摘要、语义检索与知识库。

后端 Python 3.13 + FastAPI，前端 Vue 3 + TypeScript，数据存 SQLite，以单个容器镜像交付。

## 本地运行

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

## 测试

```bash
# 后端
python -m pytest

# 前端
cd frontend && npm test
```

## 容器部署

```bash
docker compose up -d --build
```

服务监听 `8080`，数据保存在命名卷 `airss-data`，映射到容器内 `/data`。

等价的手工命令：

```bash
docker build -t airss:latest .
docker run -d --name airss \
  -p 8080:8080 \
  -v airss-data:/data \
  --restart unless-stopped \
  airss:latest
```

### 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AIRSS_DATA_DIR` | 必填 | 数据目录，容器内为 `/data` |
| `AIRSS_PORT` | `8080` | 监听端口 |
| `AIRSS_HOST` | `0.0.0.0` | 监听地址 |
| `AIRSS_INSTANCE_NAME` | `AIRSS` | 实例显示名 |
| `AIRSS_LOG_LEVEL` | `info` | 日志级别 |
| `AIRSS_SESSION_TTL_DAYS` | `30` | 会话有效期 |
| `AIRSS_COOKIE_SECURE` | `true` | 会话 Cookie 是否带 `Secure` |
| `AIRSS_BEHIND_PROXY` | `true` | 是否信任反向代理的 `X-Forwarded-Proto` |
| `AIRSS_FETCH_CONCURRENCY` | `5` | 同时进行的抓取数（1–32） |
| `AIRSS_SHUTDOWN_TIMEOUT` | `25` | 收到 SIGTERM 后最长收尾秒数 |
| `AIRSS_STATIC_DIR` | 自动查找 | 前端产物目录 |

### 部署注意

- **数据卷必须落在本地文件系统。** WAL 依赖 `-shm` 文件的内存映射，放在 NFS/SMB 上会报 `disk I/O error` 或静默损坏。
- **备份不要 `cp`。** 直接复制可能在拷贝过程中拿到不一致的快照，用 `sqlite3 airss.db "VACUUM INTO '/备份路径/airss.db'"` 导出一份一致副本。
- **只能单进程运行。** 调度器与写连接都是进程内状态，`--workers` 大于 1 会让每个进程各抓一遍源并争抢同一个数据库文件。镜像的 `CMD` 已写死 `--workers 1`，`WEB_CONCURRENCY` 非 1 时启动直接退出。
- **反向代理两处配置。** SSE 接口需要 `proxy_buffering off`，否则流式输出会被缓冲成一整块；若代理终止 TLS，请保留 `AIRSS_COOKIE_SECURE=true` 并透传 `X-Forwarded-Proto`，否则登录成功后会立刻掉线。以纯 HTTP 直接暴露时设 `AIRSS_COOKIE_SECURE=false`。
- **停止容器会在 30 秒内收尾。** 顺序是停调度器 → 等在途抓取（上限 20 秒）→ 关闭写连接触发 WAL checkpoint。强制 `docker kill` 会跳过收尾并留下 `-wal` 文件，重启时会自动重放，但下次启动变慢。

更细的部署说明（备份与恢复步骤、nginx 片段、AI 配置示例、抓取与退款策略）见 [`docs/deployment.md`](docs/deployment.md)。

## 配置项解析顺序

命令行参数 > 环境变量（`AIRSS_` 前缀）> 默认值。缺失必需项时进程以非零码退出，错误信息会点名具体变量。
