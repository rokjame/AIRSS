"""把正文切成可引用的编号段落。

为什么要编号而不是让模型自由引用：
模型无法稳定复现原文，一旦它自己生成引文，前端就没有办法把引用
映射回正文位置，"点击引用跳转"这件事就做不成。给它编号、只允许
引用编号，映射关系始终握在我们手里。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 一段少于这么多字就并到上一段：短行多是标题、署名、图注，
# 单独编号会让引用指向一个没有信息量的片段。
MIN_PARAGRAPH_CHARS = 12
MAX_PARAGRAPHS = 80
CITATION_PATTERN = re.compile(r"\[(\d{1,3})\]")


@dataclass(frozen=True)
class Passage:
    index: int
    text: str


@dataclass(frozen=True)
class NumberedBody:
    rendered: str
    passages: tuple[Passage, ...]

    def text_of(self, index: int) -> str | None:
        if 1 <= index <= len(self.passages):
            return self.passages[index - 1].text
        return None


def split_paragraphs(text: str) -> list[str]:
    blocks = [re.sub(r"\s+", " ", block).strip() for block in re.split(r"\n\s*\n", text)]
    merged: list[str] = []
    for block in blocks:
        if not block:
            continue
        if merged and len(block) < MIN_PARAGRAPH_CHARS:
            merged[-1] = f"{merged[-1]} {block}".strip()
        else:
            merged.append(block)
    return merged


def number_paragraphs(text: str, *, limit: int = MAX_PARAGRAPHS) -> NumberedBody:
    """给段落编号。超出上限的部分直接丢弃，提示词里会说明被截断。"""
    blocks = split_paragraphs(text)[:limit]
    passages = tuple(
        Passage(index=index + 1, text=block) for index, block in enumerate(blocks)
    )
    rendered = "\n\n".join(f"[{item.index}] {item.text}" for item in passages)
    return NumberedBody(rendered=rendered, passages=passages)


def cited_indices(answer: str) -> list[int]:
    """从回答里取出引用的编号，去重保序。用于校验与测试。"""
    seen: dict[int, None] = {}
    for match in CITATION_PATTERN.finditer(answer):
        seen.setdefault(int(match.group(1)), None)
    return list(seen)


__all__ = [
    "CITATION_PATTERN",
    "MAX_PARAGRAPHS",
    "NumberedBody",
    "Passage",
    "cited_indices",
    "number_paragraphs",
    "split_paragraphs",
]
