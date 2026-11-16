"""文档切分。

三个约束来自检索质量而非实现便利：

**片段要够长才有语义**。300–500 token 是一个段落或小节的信息量；
切成 50 token 的碎块，向量就只剩"这句话在讲什么"，跨段落的问题
检索不到。切到 2000 token，一个片段里混了三四个主题，向量被平均
掉，反而谁都匹配不上。

**不切断句子**。切在句子中间会让引用显示成半句话，读者无法判断
上下文。所以先按段落、超长段落再按句子，只在句子内部还没有边界时
才硬切。

**相邻片段重叠一句**。问题恰好落在片段边界时，答案可能被切成两半
分属两个片段，各自都不完整。重叠一句能让至少一个片段包含完整表述，
代价是存储增加约 5%。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from airss.ai.types import estimate_tokens

TARGET_MIN_TOKENS = 300
TARGET_MAX_TOKENS = 500
OVERLAP_SENTENCES = 1

# 没有任何标点的超长文本（日志、代码）硬切时的粒度
HARD_SPLIT_TOKENS = 400
# 单片段的字符上限，防止 estimate_tokens 严重低估时爆内存
MAX_UNIT_CHARS = 8000

_PARAGRAPH_RE = re.compile(r"\n\s*\n")
# 中英文句末标点后切分；保留标点在前一句末尾
_SENTENCE_RE = re.compile(r"(?<=[。！？；!?;])|(?<=\.)\s+")


@dataclass(frozen=True)
class ChunkSpec:
    text: str
    token_count: int


def _paragraphs(text: str) -> list[str]:
    blocks: list[str] = []
    for raw in _PARAGRAPH_RE.split(text):
        block = raw.strip()
        if block:
            blocks.append(block)
    return blocks


def _sentences(paragraph: str) -> list[str]:
    parts: list[str] = []
    for raw in _SENTENCE_RE.split(paragraph):
        piece = (raw or "").strip()
        if piece:
            parts.append(piece)
    return parts or [paragraph.strip()]


def _hard_split(text: str) -> list[str]:
    """按字符硬切，用于没有标点的超长文本。

    按 `MAX_UNIT_CHARS` 与 `HARD_SPLIT_TOKENS` 取较小者换算的字符数，
    保证结果不会既超 token 上限又超字符上限。
    """
    if len(text) <= MAX_UNIT_CHARS and estimate_tokens(text) <= TARGET_MAX_TOKENS:
        return [text]
    # 中文 1 字 ≈ 1 token，用 token 预算直接当字符预算
    limit = min(MAX_UNIT_CHARS, HARD_SPLIT_TOKENS)
    return [text[start : start + limit] for start in range(0, len(text), limit)]


def _units(text: str) -> list[str]:
    """把正文拆成不超上限的最小单元，后续只做合并不做再切。"""
    units: list[str] = []
    for paragraph in _paragraphs(text):
        if len(paragraph) <= MAX_UNIT_CHARS and estimate_tokens(paragraph) <= TARGET_MAX_TOKENS:
            units.append(paragraph)
            continue
        for sentence in _sentences(paragraph):
            units.extend(_hard_split(sentence))
    return units


def _tail_sentence(unit: str) -> str:
    sentences = _sentences(unit)
    return sentences[-1] if sentences else ""


def split_text(
    text: str,
    *,
    target_min: int = TARGET_MIN_TOKENS,
    target_max: int = TARGET_MAX_TOKENS,
    overlap_sentences: int = OVERLAP_SENTENCES,
) -> list[ChunkSpec]:
    """切成目标粒度的片段。空文本返回空列表。"""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    specs: list[ChunkSpec] = []
    buffer: list[str] = []
    buffer_tokens = 0

    def flush() -> None:
        nonlocal buffer, buffer_tokens
        if not buffer:
            return
        joined = "\n\n".join(buffer).strip()
        if joined:
            specs.append(ChunkSpec(text=joined, token_count=estimate_tokens(joined)))
        buffer = []
        buffer_tokens = 0

    for unit in _units(cleaned):
        tokens = estimate_tokens(unit)
        if buffer and buffer_tokens + tokens > target_max:
            previous = buffer
            flush()
            if overlap_sentences > 0:
                tail = _tail_sentence(previous[-1])
                if tail and estimate_tokens(tail) + tokens <= target_max:
                    buffer = [tail]
                    buffer_tokens = estimate_tokens(tail)
        buffer.append(unit)
        buffer_tokens += tokens
    flush()

    # 太短的尾巴并进上一片：单独一个 20 字的片段几乎是纯噪声
    if len(specs) >= 2 and specs[-1].token_count < target_min // 3:
        last = specs.pop()
        merged = f"{specs[-1].text}\n\n{last.text}"
        specs[-1] = ChunkSpec(text=merged, token_count=estimate_tokens(merged))
    return specs


__all__ = [
    "ChunkSpec",
    "OVERLAP_SENTENCES",
    "TARGET_MAX_TOKENS",
    "TARGET_MIN_TOKENS",
    "split_text",
]
