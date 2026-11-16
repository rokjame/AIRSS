"""把上传的文件变成纯文本。

三件事必须做对：

**解析放在独立进程里**。PDF 解析库遇到畸形文件时可能死循环或吃掉几百 MB
内存。放在线程里做不到"停下来"——Python 线程无法被强制中断，超时只能
放弃等待，而那个线程和它占的内存会一直留在服务进程里。用进程则可以
直接 terminate，代价是一次进程启动的开销（几十毫秒）。

**先看大小再看格式**。体积检查在读入内容之前做，否则一个 2GB 的文件
会先被读进内存再被拒绝。

**格式白名单而不是黑名单**。只接受确实能解析成文本的格式；宏、压缩包、
图片一律拒绝——它们进来只会得到一段乱码，用户以为上传成功了。
"""

from __future__ import annotations

import io
import logging
import multiprocessing
import re
from pathlib import Path

log = logging.getLogger(__name__)

# 单文件上限。20MB 的 PDF 已经是几百页，再大更可能是扫描件（解析不出文本）
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
# 解析超时。正常 PDF 一秒内出结果，卡住的多半是畸形文件
PARSE_TIMEOUT_SECONDS = 30.0
# 解析出的正文上限，防止极端文件把库撑爆
MAX_TEXT_CHARS = 2_000_000

TEXT_SUFFIXES = frozenset({".txt", ".md", ".markdown"})
PDF_SUFFIXES = frozenset({".pdf"})
ALLOWED_SUFFIXES = TEXT_SUFFIXES | PDF_SUFFIXES

PDF_MAGIC = b"%PDF-"

_WHITESPACE_RE = re.compile(r"[ \t\u00a0]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


class ExtractError(ValueError):
    """面向用户的上传错误。message 可以直接显示。"""


def check_upload(filename: str, data: bytes) -> str:
    """校验体积与格式，返回规范化后的后缀。"""
    if not data:
        raise ExtractError("文件是空的")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ExtractError(
            f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限，请拆分后再上传"
        )

    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        allowed = "、".join(sorted(item.lstrip(".") for item in ALLOWED_SUFFIXES))
        raise ExtractError(f"不支持这种文件类型，目前只接受 {allowed}")

    # 后缀可以随便改，PDF 再看一眼文件头，避免把二进制当文本解出乱码
    if suffix in PDF_SUFFIXES and not data.startswith(PDF_MAGIC):
        raise ExtractError("这个文件不是有效的 PDF")
    if suffix in TEXT_SUFFIXES and _looks_binary(data):
        raise ExtractError("这个文件看起来不是纯文本，请确认格式")
    return suffix


def _looks_binary(data: bytes) -> bool:
    sample = data[:4096]
    if b"\x00" in sample:
        return True
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        # 只有错误落在采样窗口内才算二进制；窗口外可能只是多字节字符被截断
        return exc.start < len(sample) - 4
    return False


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractError("无法识别文件编码，请另存为 UTF-8 后重试")


def _clean(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _WHITESPACE_RE.sub(" ", normalized)
    lines = [line.strip() for line in normalized.split("\n")]
    joined = "\n".join(lines)
    return _BLANK_LINES_RE.sub("\n\n", joined).strip()[:MAX_TEXT_CHARS]


def _read_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        # 空密码能开的加密 PDF 很常见（只限制了编辑），试一次；失败就报错
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise ExtractError("这个 PDF 有密码保护，无法读取") from exc
    pages: list[str] = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - 单页坏掉不该放弃整份文档
            log.warning("PDF 有一页解析失败，已跳过")
            continue
    return "\n\n".join(pages)


def _parse_worker(suffix: str, data: bytes, pipe: object) -> None:
    """子进程入口。任何异常都转成字符串回传，父进程负责翻译成用户可读文案。"""
    conn = pipe
    try:
        if suffix in PDF_SUFFIXES:
            text = _read_pdf(data)
        else:
            text = _decode_text(data)
        conn.send(("ok", _clean(text)))  # type: ignore[attr-defined]
    except ExtractError as exc:
        conn.send(("error", str(exc)))  # type: ignore[attr-defined]
    except BaseException as exc:  # noqa: BLE001
        conn.send(("crash", f"{type(exc).__name__}: {exc}"))  # type: ignore[attr-defined]


def extract_text(filename: str, data: bytes) -> str:
    """校验并在独立进程里解析，返回清洗后的正文。"""
    suffix = check_upload(filename, data)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_parse_worker, args=(suffix, data, child), daemon=True)
    process.start()
    child.close()

    try:
        if not parent.poll(PARSE_TIMEOUT_SECONDS):
            raise ExtractError("文件解析超时，可能是文件损坏或过于复杂")
        kind, payload = parent.recv()
    except EOFError as exc:
        raise ExtractError("文件解析失败，请确认文件是否完整") from exc
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
        process.join(timeout=5.0)

    if kind == "ok":
        text = str(payload).strip()
        if len(text) < 20:
            raise ExtractError(
                "没有从文件里提取到有效文本。如果是扫描版 PDF，需要先做文字识别"
            )
        return text
    if kind == "error":
        raise ExtractError(str(payload))
    log.warning("文档解析子进程异常：%s", payload)
    raise ExtractError("文件解析失败，请确认文件是否完整或换一个文件")


__all__ = [
    "ALLOWED_SUFFIXES",
    "ExtractError",
    "MAX_UPLOAD_BYTES",
    "PARSE_TIMEOUT_SECONDS",
    "check_upload",
    "extract_text",
]
