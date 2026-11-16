"""脚本源的执行边界。

这些测试大多在验证"不能做什么"：路径穿越、任意命令、无限运行、
无限输出。脚本源是唯一会执行代码的入口，边界比功能更重要。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from airss.feed import scripts


def write_script(root: Path, name: str, body: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


SIMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>脚本源</title>
<item><title>第一篇</title><link>https://example.com/1</link></item>
<item><title>第二篇</title><link>https://example.com/2</link></item>
</channel></rss>
"""


def test_resolve_finds_script_under_data_dir(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "feed.py", "print('hi')")

    path = scripts.resolve(tmp_path, "feed.py")

    assert path == (root / "feed.py").resolve()


def test_resolve_rejects_parent_escape(tmp_path: Path):
    outside = tmp_path / "secret.py"
    outside.write_text("print('pwned')", encoding="utf-8")

    with pytest.raises(scripts.ScriptError) as exc:
        scripts.resolve(tmp_path, "../secret.py")

    assert "scripts/" in str(exc.value)


def test_resolve_rejects_absolute_path(tmp_path: Path):
    outside = tmp_path / "abs.py"
    outside.write_text("print('pwned')", encoding="utf-8")

    with pytest.raises(scripts.ScriptError):
        scripts.resolve(tmp_path, str(outside))


def test_resolve_rejects_unknown_suffix(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "feed.exe", "nope")

    with pytest.raises(scripts.ScriptError) as exc:
        scripts.resolve(tmp_path, "feed.exe")

    assert "不支持的脚本类型" in str(exc.value)


def test_resolve_rejects_missing_file(tmp_path: Path):
    (scripts.scripts_root(tmp_path)).mkdir(parents=True, exist_ok=True)

    with pytest.raises(scripts.ScriptError) as exc:
        scripts.resolve(tmp_path, "nothing.py")

    assert "不存在" in str(exc.value)


def test_resolve_rejects_empty_name(tmp_path: Path):
    with pytest.raises(scripts.ScriptError) as exc:
        scripts.resolve(tmp_path, "")

    assert "script" in str(exc.value)


async def test_run_returns_stdout(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "feed.py", "print('<rss>ok</rss>')")

    out = await scripts.run(tmp_path, {"script": "feed.py"})

    assert out.strip().startswith(b"<rss>")


async def test_run_passes_arguments(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "echo.py", "import sys; print(' '.join(sys.argv[1:]))")

    out = await scripts.run(tmp_path, {"script": "echo.py", "args": ["a", "b"]})

    assert out.strip() == b"a b"


async def test_run_reports_nonzero_exit_with_stderr(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(
        root,
        "boom.py",
        "import sys; sys.stderr.write('数据库连不上'); sys.exit(3)",
    )

    with pytest.raises(scripts.ScriptError) as exc:
        await scripts.run(tmp_path, {"script": "boom.py"})

    message = str(exc.value)
    assert "退出码 3" in message
    assert "数据库连不上" in message


async def test_run_rejects_empty_output(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "empty.py", "pass")

    with pytest.raises(scripts.ScriptError) as exc:
        await scripts.run(tmp_path, {"script": "empty.py"})

    assert "没有输出" in str(exc.value)


async def test_run_kills_on_timeout(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "slow.py", "import time; time.sleep(30); print('late')")

    with pytest.raises(scripts.ScriptError) as exc:
        await scripts.run(tmp_path, {"script": "slow.py", "timeout": 1})

    assert "秒" in str(exc.value)


async def test_timeout_is_clamped_to_range(tmp_path: Path):
    """配置里写 0 或 100000 都要被夹到合法区间，否则 0 会让脚本立刻被杀。"""
    assert scripts._timeout_of({"timeout": 0}) == scripts.MIN_TIMEOUT
    assert scripts._timeout_of({"timeout": 10_000}) == scripts.MAX_TIMEOUT
    assert scripts._timeout_of({"timeout": "abc"}) == scripts.DEFAULT_TIMEOUT
    assert scripts._timeout_of({}) == scripts.DEFAULT_TIMEOUT


async def test_env_does_not_leak_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AIRSS_SECRET", "must-not-leak")
    root = scripts.scripts_root(tmp_path)
    write_script(root, "env.py", "import os; print(os.environ.get('AIRSS_SECRET', 'clean'))")

    out = await scripts.run(tmp_path, {"script": "env.py"})

    assert out.strip() == b"clean"


async def test_stdout_is_utf8(tmp_path: Path):
    root = scripts.scripts_root(tmp_path)
    write_script(root, "cn.py", "print('中文输出')")

    out = await scripts.run(tmp_path, {"script": "cn.py"})

    assert out.decode("utf-8").strip() == "中文输出"


def test_python_uses_current_interpreter():
    """用 sys.executable 而不是 PATH 上的 python：服务跑在 venv 里时，
    PATH 上的可能是另一个解释器，脚本会缺依赖。"""
    assert scripts._INTERPRETERS[".py"] == (sys.executable,)
