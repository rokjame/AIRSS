"""提示词模板与版本号。

版本号参与缓存键。改提示词时把对应条目的版本 +1：
- 旧缓存仍然能读（用户不会突然看不到东西）
- 新请求走新提示词
- 想彻底清掉旧结果可以调 cache.purge_feature

模板本身放在代码里而不是数据库：提示词与解析逻辑是配套的，
分开放会让"改了一行模板，解析还是按老格式"这种问题很难被发现。
"""

from __future__ import annotations

from dataclasses import dataclass

# 全局的"提示词体系版本"。所有模板共享一个大版本，改动任一模板时
# 只提升对应 feature 的版本号即可，不必动这个。
SYSTEM_BASE = (
    "你是一个严谨的阅读助手。你的回答必须完全基于用户提供的内容。"
    "如果提供的内容不足以回答问题，直接说明缺少什么信息，不要猜测或补充内容之外的事实。"
    "引用原文时用「」标出，不要编造没有出现在原文中的句子。"
)


@dataclass(frozen=True)
class Prompt:
    version: str
    system: str
    user_template: str

    def render(self, **values: str) -> str:
        # 用 str.format_map 的宽松变体：缺字段时报清楚哪个没给，
        # 而不是抛 KeyError 让人猜
        try:
            return self.user_template.format(**values)
        except KeyError as exc:
            raise KeyError(f"提示词模板缺少参数 {exc.args[0]}") from None


SUMMARY_SHORT = Prompt(
    version="summary-short-v1",
    system=SYSTEM_BASE + " 现在请为文章写一段简明的摘要。",
    user_template=(
        "标题：{title}\n\n正文：\n{body}\n\n"
        "请用 3 到 5 句话概括这篇文章的核心内容，先给结论再给依据。"
        "只输出摘要正文，不要加标题或前缀。"
    ),
)

SUMMARY_DETAILED = Prompt(
    version="summary-detailed-v1",
    system=SYSTEM_BASE + " 现在请为文章写一份结构化摘要。",
    user_template=(
        "标题：{title}\n\n正文：\n{body}\n\n"
        "请按以下结构输出：\n"
        "1. 一句话主旨\n"
        "2. 关键要点（3 到 6 条，每条一行）\n"
        "3. 值得注意的细节或数据\n"
        "只输出上述内容，不要重复原文。"
    ),
)

TRANSLATE = Prompt(
    version="translate-v1",
    system=(
        "你是一个专业译者。把用户给出的文本翻译成目标语言，"
        "保持原文的段落划分与技术术语准确性。"
        "不要添加解释、不要总结、不要保留原文。"
    ),
    user_template="目标语言：{lang}\n\n{body}",
)

ARTICLE_QA = Prompt(
    version="article-qa-v2",
    system=(
        SYSTEM_BASE
        + " 你正在就某一篇文章回答用户的问题。"
        + "文章内容按段落编号给出，编号形如 [1]、[2]。"
        + "引用原文时必须在句末标出所依据的段落编号，例如「原文表述」[2]。"
        + "只能引用给出的编号，不要编造编号；如果文章没有提到，明确说文章未涉及，"
        + "并说明还需要什么信息才能回答。"
    ),
    user_template=(
        "文章标题：{title}\n\n文章内容：\n{body}\n\n"
        "对话历史：\n{history}\n\n用户问题：{question}"
    ),
)

BATCH_REDUCE = Prompt(
    version="batch-reduce-v1",
    system=(
        "你是一个资讯编辑。下面给出了多篇文章的摘要，请归纳出这段时间的整体情况。"
        "只在摘要中确实有依据时才能归纳，不要引入外部信息。"
    ),
    user_template=(
        "以下是 {count} 篇文章的摘要：\n\n{summaries}\n\n"
        "请输出两部分：\n"
        "第一部分「重点事件」：把讲同一件事的多篇文章合并成一条，说明事件的来龙去脉。\n"
        "第二部分「其余速览」：每篇一行，格式为「标题 — 一句话要点」。\n"
        "如果某几篇内容重复，合并后注明涉及几篇。"
    ),
)

READING_REPORT = Prompt(
    version="reading-report-v1",
    system=(
        "你是一个阅读复盘助手。用户会给出他在这段时间读过的文章，每篇带一个编号，"
        "形如 [1]、[2]。你的任务是复盘这些阅读，而不是逐篇复述。"
        "所有判断必须来自给出的文章内容：文章没有提到的事情一律不要写，也不要补充背景知识。"
        "标注了「摘要」的文章只是 RSS 摘要，信息可能不完整；如果结论依赖这类文章，"
        "请在 caveats 里说明。"
        "只输出 JSON，不要输出 Markdown 代码块标记或任何解释。"
    ),
    user_template=(
        "时间范围：{period}\n共 {count} 篇。\n\n{sources}\n\n"
        "请输出以下 JSON：\n"
        '{{"overview": "整体回顾，2 到 5 句，说明这段时间的阅读重心与它们的关联",\n'
        '  "topics": [{{"title": "主题名", "summary": "这个主题下这些文章共同说明了什么，可以互相印证或存在分歧", '
        '"source_ids": [1, 3]}}],\n'
        '  "reading_order": [{{"source_id": 2, "reason": "为什么建议按这个顺序读，例如先读背景再读结论"}}],\n'
        '  "caveats": ["信息不足或需要提醒的地方"]}}\n\n'
        "约束：\n"
        "1. topics 给 1 到 12 个，按重要性排序；每个 topic 至少要引用 1 个编号，"
        "编号只能来自上面出现过的，且同一个 topic 内不要重复。\n"
        "2. reading_order 最多 5 条，只挑真正值得优先读的文章。\n"
        "3. caveats 最多 8 条，可以是摘要不全、样本太少、时间跨度太短等；没有就给空数组。\n"
        "4. 所有编号必须用整数，不要写成 \"[1]\" 或 \"1\"。"
    ),
)

TAGGING = Prompt(
    version="tagging-v1",
    system=(
        "你是一个内容标注器。只输出 JSON，不要输出解释或 Markdown 代码块标记。"
    ),
    user_template=(
        "标题：{title}\n\n正文：\n{body}\n\n"
        "请提取这篇文章的主题标签与提到的实体。输出格式：\n"
        '{{"tags": ["标签1", "标签2"], "entities": [{{"name": "实体名", "kind": "person|org|product|place|event|other"}}]}}\n'
        "标签控制在 2 到 5 个，用简洁的中文名词；实体只取文中明确提到且重要的。"
    ),
)


KB_QA = Prompt(
    version="kb-qa-v1",
    system=(
        SYSTEM_BASE
        + " 你正在根据用户的知识库回答问题。"
        + "资料按编号给出，编号形如 [1]、[2]，每条前面标注了来源文档标题。"
        + "引用时必须在句末标出所依据的编号，例如「原文表述」[2]。"
        + "只能引用给出的编号；如果资料里没有答案，明确说知识库中没有相关内容，"
        + "并建议用户补充哪些资料。"
    ),
    user_template=(
        "知识库资料：\n\n{context}\n\n"
        "对话历史：\n{history}\n\n用户问题：{question}"
    ),
)

BATCH_QA = Prompt(
    version="batch-qa-v1",
    system=(
        SYSTEM_BASE
        + " 你正在对用户订阅源中的多篇文章进行跨篇分析与问答。"
        + "文章按编号给出，编号形如 [1]、[2]，每篇附有标题与正文/摘要节选。"
        + "引用某篇文章的观点或数据时，必须在句末标出对应文章编号，例如「原文表述」[2]。"
        + "只能引用给出的编号，不要编造编号或补充未出现在资料中的事实。"
    ),
    user_template=(
        "共 {count} 篇待分析文章：\n\n{context}\n\n"
        "对话历史：\n{history}\n\n用户问题：{question}"
    ),
)


def summary_prompt(detailed: bool) -> Prompt:
    return SUMMARY_DETAILED if detailed else SUMMARY_SHORT


__all__ = [
    "ARTICLE_QA",
    "BATCH_QA",
    "BATCH_REDUCE",
    "KB_QA",
    "READING_REPORT",
    "SUMMARY_DETAILED",
    "SUMMARY_SHORT",
    "SYSTEM_BASE",
    "TAGGING",
    "TRANSLATE",
    "Prompt",
    "summary_prompt",
]
