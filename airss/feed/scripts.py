"""外部脚本源：执行管理员放在数据目录里的脚本，读它的标准输出。

脚本源是唯一的"代码执行"入口，因此边界必须写死在这里而不是散落在调用方：

- 路径只能落在 `<data_dir>/scripts/` 内。`source_config` 里存的是相对名，
  不接受绝对路径；解析后还要再比一次前缀，挡住 `../../etc/passwd` 与符号链接。
- 解释器由扩展名决定，不允许配置任意命令行——否则 source_config 就成了
  "任意命令执行"的开关。
- 超时后 kill，输出有体积上限。脚本卡死或吐出几百 MB 时不能把进程拖垮。
- 环境变量只透传最小集合。全量继承会把实例的加密密钥与数据库路径泄露给脚本。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR_NAME = "scripts"

DEFAULT_TIMEOUT = 30.0
MIN_TIMEOUT = 1.0
MAX_TIMEOUT = 300.0
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_ARGS = 20
STDERR_PREVIEW = 500

# 扩展名 → 解释器前缀。Python 用当前解释器而不是 "python"：
# 服务可能跑在 venv 里，PATH 上的 python 未必是同一个，脚本会缺依赖。
_INTERPRETERS: dict[str, tuple[str, ...]] = {
    ".py": (sys.executable,),
    ".sh": ("bash",),
    ".ps1": ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"),
    ".js": ("node",),
    ".mjs": ("node",),
    ".rb": ("ruby",),
}

# 只透传这些。缺 SYSTEMROOT 时 Windows 上很多子进程起不来。
_ENV_KEEP = frozenset(
    {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL"}
)


class ScriptError(RuntimeError):
    """脚本源失败。消息面向用户，不带堆栈。"""


def scripts_root(data_dir: Path) -> Path:
    return data_dir / SCRIPTS_DIR_NAME


def resolve(data_dir: Path, name: str) -> Path:
    """把配置里的脚本名解析成绝对路径，并做完全部路径校验。"""
    text = (name or "").strip()
    if not text:
        raise ScriptError("脚本源缺少 script 配置")

    root = scripts_root(data_dir).resolve()
    candidate = (root / text).resolve()
    # resolve 之后再比：符号链接指向目录外时这里也会被挡下
    if candidate != root and root not in candidate.parents:
        raise ScriptError("脚本必须放在数据目录的 scripts/ 下")

    if not candidate.is_file():
        raise ScriptError(f"脚本不存在：{text}")

    suffix = candidate.suffix.lower()
    if suffix not in _INTERPRETERS:
        supported = "、".join(sorted(_INTERPRETERS))
        raise ScriptError(f"不支持的脚本类型：{suffix or '（无扩展名）'}，只支持 {supported}")

    return candidate


def _timeout_of(config: dict[str, object]) -> float:
    raw = config.get("timeout", DEFAULT_TIMEOUT)
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return min(MAX_TIMEOUT, max(MIN_TIMEOUT, value))


def _args_of(config: dict[str, object]) -> list[str]:
    raw = config.get("args")
    if not isinstance(raw, list):
        return []
    # 只收字符串：数字/布尔混进来会让 argv 类型不一致而在 Windows 上炸
    return [str(item) for item in raw[:MAX_ARGS]]


def _env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key in _ENV_KEEP}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_sync(argv: list[str], *, cwd: Path, timeout: float) -> bytes:
    try:
        process = subprocess.Popen(
            argv,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_env(),
        )
    except FileNotFoundError:
        raise ScriptError(f"找不到解释器：{Path(argv[0]).name}") from None
    except OSError as exc:
        raise ScriptError(f"脚本无法启动：{exc}") from None

    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        # 再等一下回收管道，否则僵尸进程会留在 Windows 上
        process.communicate()
        raise ScriptError(f"脚本执行超过 {timeout:.0f} 秒，已中止") from None

    if len(out) > MAX_OUTPUT_BYTES:
        raise ScriptError(f"脚本输出超过上限 {MAX_OUTPUT_BYTES // 1024} KB，已丢弃")

    if process.returncode != 0:
        detail = err.decode("utf-8", errors="replace").strip()[:STDERR_PREVIEW]
        raise ScriptError(
            f"脚本以退出码 {process.returncode} 结束" + (f"：{detail}" if detail else "")
        )

    if not out.strip():
        raise ScriptError("脚本没有输出任何内容")

    return out


async def run(
    data_dir: Path,
    config: dict[str, object],
    *,
    timeout: float | None = None,
) -> bytes:
    """执行脚本并返回它的标准输出。

    放到线程里跑：脚本是同步阻塞的，直接在事件循环里执行会卡住所有刷新。
    """
    path = resolve(data_dir, str(config.get("script") or ""))
    argv = [*_INTERPRETERS[path.suffix.lower()], str(path), *_args_of(config)]
    limit = _timeout_of(config) if timeout is None else timeout
    return await asyncio.to_thread(_run_sync, argv, cwd=path.parent, timeout=limit)


__all__ = [
    "DEFAULT_TIMEOUT",
    "MAX_OUTPUT_BYTES",
    "SCRIPTS_DIR_NAME",
    "ScriptError",
    "resolve",
    "run",
    "scripts_root",
]
