"""实例配置：环境变量为底，命令行参数覆盖，缺失必需项时启动即失败。"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field
from pathlib import Path

ENV_PREFIX = "AIRSS_"


class ConfigError(RuntimeError):
    """配置缺失或非法。消息中必须包含变量名或参数名。"""


def _env(name: str) -> str | None:
    value = os.environ.get(ENV_PREFIX + name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _as_bool(name: str, raw: str) -> bool:
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(
        f"{name} 的值 {raw!r} 无法识别为布尔值，可用 1/0、true/false、yes/no、on/off。"
    )


def _as_int(name: str, raw: str, *, minimum: int, maximum: int) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} 的值 {raw!r} 不是整数。") from None
    if not minimum <= value <= maximum:
        raise ConfigError(
            f"{name} 的值 {value} 超出范围 [{minimum}, {maximum}]。"
        )
    return value


@dataclass(frozen=True)
class Config:
    """不可变配置对象，在启动时一次性构造。"""

    data_dir: Path
    instance_name: str = "AIRSS"
    host: str = "0.0.0.0"
    port: int = 8080
    db_filename: str = "airss.db"
    session_ttl_days: int = 30
    cookie_secure: bool = True
    behind_proxy: bool = True
    log_level: str = "info"
    fetch_concurrency: int = 5
    static_dir: Path | None = None
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.data_dir / self.db_filename

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def scripts_dir(self) -> Path:
        """脚本源放脚本的地方。预先建好，管理员才知道该往哪放。"""
        return self.data_dir / "scripts"

    @property
    def resolved_static_dir(self) -> Path:
        """前端构建产物目录：显式指定优先，否则走默认查找。"""
        if self.static_dir is not None:
            return self.static_dir
        return default_static_dir()

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.scripts_dir.mkdir(parents=True, exist_ok=True)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="airss",
        description="AIRSS：自部署的多用户 RSS 阅读服务",
    )
    p.add_argument("--data-dir", metavar="PATH", help="数据目录（含数据库与上传文件）")
    p.add_argument("--port", metavar="N", help="监听端口，默认 8080")
    p.add_argument("--host", metavar="ADDR", help="监听地址，默认 0.0.0.0")
    p.add_argument("--instance-name", metavar="NAME", help="实例显示名")
    p.add_argument("--log-level", metavar="LEVEL", help="日志级别，默认 info")
    p.add_argument(
        "--static-dir",
        metavar="PATH",
        help="前端构建产物目录，默认自动查找 frontend/dist",
    )
    p.add_argument(
        "--no-cookie-secure",
        action="store_true",
        help="会话 Cookie 不带 Secure 标记（仅在纯 HTTP 部署时使用）",
    )
    return p


def load_config(argv: list[str] | None = None) -> Config:
    """构造配置。优先级：命令行 > 环境变量 > 默认值。

    任何非法或缺失的必需项都抛 ConfigError，消息里点名具体的变量或参数。
    """
    args = _parser().parse_args(argv)

    data_dir_raw = args.data_dir or _env("DATA_DIR")
    if not data_dir_raw:
        raise ConfigError(
            "缺少数据目录。请设置环境变量 AIRSS_DATA_DIR 或传入 --data-dir，"
            "例如 AIRSS_DATA_DIR=/data 或 --data-dir ./data"
        )
    data_dir = Path(data_dir_raw).expanduser()
    if not data_dir.is_absolute():
        data_dir = Path.cwd() / data_dir

    port_raw = args.port or _env("PORT") or "8080"
    port = _as_int("AIRSS_PORT / --port", port_raw, minimum=1, maximum=65535)

    ttl_raw = _env("SESSION_TTL_DAYS") or "30"
    ttl = _as_int("AIRSS_SESSION_TTL_DAYS", ttl_raw, minimum=1, maximum=365)

    if args.no_cookie_secure:
        cookie_secure = False
    else:
        secure_raw = _env("COOKIE_SECURE")
        cookie_secure = (
            _as_bool("AIRSS_COOKIE_SECURE", secure_raw) if secure_raw else True
        )

    proxy_raw = _env("BEHIND_PROXY")
    behind_proxy = _as_bool("AIRSS_BEHIND_PROXY", proxy_raw) if proxy_raw else True

    # 并发抓取数。上限 32：单个实例对外的连接数不该无限开，
    # 否则反代或目标站会先把我们限流。
    concurrency = _as_int(
        "AIRSS_FETCH_CONCURRENCY",
        _env("FETCH_CONCURRENCY") or "5",
        minimum=1,
        maximum=32,
    )

    return Config(
        data_dir=data_dir,
        instance_name=args.instance_name or _env("INSTANCE_NAME") or "AIRSS",
        host=args.host or _env("HOST") or "0.0.0.0",
        port=port,
        db_filename=_env("DB_FILENAME") or "airss.db",
        session_ttl_days=ttl,
        cookie_secure=cookie_secure,
        behind_proxy=behind_proxy,
        log_level=(args.log_level or _env("LOG_LEVEL") or "info").lower(),
        fetch_concurrency=concurrency,
        static_dir=Path(args.static_dir).expanduser().resolve()
        if args.static_dir
        else _static_dir_from_env(),
    )


def _static_dir_from_env() -> Path | None:
    raw = _env("STATIC_DIR")
    return Path(raw).expanduser().resolve() if raw else None


def default_static_dir() -> Path:
    """默认前端产物目录：包内 static（容器镜像）优先，其次仓库根的 frontend/dist。"""
    candidates = [
        Path(__file__).resolve().parent.parent / "static",
        Path(__file__).resolve().parents[2] / "frontend" / "dist",
    ]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return candidates[0]
