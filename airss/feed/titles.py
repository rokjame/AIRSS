"""标题清洗与推导。

订阅源给的标题经常不是标题：Telegram 频道把「🖼 #News」当标题，真正的
内容埋在摘要里；也有源干脆给个空串。这里只提供纯函数，由解析层决定
何时调用——不按源特判，只看文本本身长什么样。
"""

from __future__ import annotations

import re

# 表情、国旗、箭头、几何符号：判断标题「还有什么字」时要抹掉的码位。
# 注意只看字符类别，不猜语义——正文里合法出现的全角标点不在其中。
_DECORATION = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # 表情与图形
    "\u2190-\u21FF"  # 箭头
    "\u2300-\u23FF"  # 技术符号（⌚⏰ 等）
    "\u2460-\u24FF"  # 带圈数字与字母
    "\u25A0-\u27BF"  # 几何图形、杂项符号、装饰符号
    "\u2900-\u297F"  # 补充箭头
    "\u2B00-\u2BFF"  # 杂项符号与箭头
    "\u3030\u303D\u3297\u3299"
    "\uFE0F\u200D"  # 变体选择符、零宽连接符
    "\U0001F1E6-\U0001F1FF"  # 区域指示符（国旗）
    "\u20E3"  # 组合用封闭键帽（1️⃣ 的组成部分）
    "]+"
)

# 话题标签。Telegram 频道常把一串标签当标题，如「#News #Economics」。
_HASHTAG = re.compile(r"#[^\s#]{1,40}")

# 附件名当标题：`📄 风口研报20261124-5.png - 3.3 MB`。Telegram 的「文件」帖在
# RSS 里没有正文标题，RSSHub 就把文件名拼上体积塞进 title。这种标题没有任何
# 信息量，列表里十几条长得一模一样，得从摘要里重新推。
_ATTACHMENT_TITLE = re.compile(
    r"^\s*\S{1,120}\.(?:png|jpe?g|gif|webp|avif|pdf|zip|rar|7z|mp4|mp3|m4a|wav|"
    r"docx?|xlsx?|pptx?|txt|csv)\s*(?:[-–—]\s*)?[\d.]+\s*[KMGT]?B\s*$",
    re.I,
)

# 摘要开头同样带着文件名与体积（`风口研报20261124-5.png3.3 MB【风口研报·公司】…`），
# 推标题前先削掉，否则推出来的「标题」还是文件名。
_ATTACHMENT_LEAD = re.compile(
    r"^\s*\S{1,120}\.(?:png|jpe?g|gif|webp|avif|pdf|zip|rar|7z|mp4|mp3|m4a|wav|"
    r"docx?|xlsx?|pptx?|txt|csv)\s*(?:[-–—]\s*)?[\d.]+\s*[KMGT]?B\s*",
    re.I,
)

# 附件帖的标题就是文件名加体积，如「📄 风口研报20261124-5.png - 3.3 MB」。这种标题
# 什么信息都没说，真正的内容说明在摘要第一段里。
_ATTACHMENT_TITLE = re.compile(
    r"^[\s\U0001F000-\U0001FAFF]*"  # 前导表情
    r"[^\s。；]{1,120}\.(?:png|jpe?g|gif|webp|avif|pdf|zip|rar|"
    r"mp4|mkv|mp3|m4a|ogg|docx?|xlsx?|pptx?|txt|csv)"
    r"\s*(?:[-–—·]\s*)?[\d.,]+\s*[KMGT]?B\s*$",
    re.I,
)

# 摘要开头重复的那段文件名与体积，推导标题时先切掉。
_ATTACHMENT_LEAD = re.compile(
    r"^\s*[^\s。；]{1,120}\.(?:png|jpe?g|gif|webp|avif|pdf|zip|rar|"
    r"mp4|mkv|mp3|m4a|ogg|docx?|xlsx?|pptx?|txt|csv)"
    r"\s*(?:[-–—·]\s*)?[\d.,]+\s*[KMGT]?B\s*(?:[·•|]\s*[^【\s][^【]{0,20})?",
    re.I,
)

_SPACES = re.compile(r"[ \t\u00a0\u3000]+")

# 推导出的标题上限。比正常标题短一些：它只是让列表一行能放下。
DERIVED_TITLE_MAX_CHARS = 60

# 少于这么多字母/数字/汉字的结果没有信息量，不如保留原标题。
MIN_DERIVED_CHARS = 4

# 句子结束符：遇到就截断，别把整段摘要端上来。
_SENTENCE_END = re.compile(r"[。！？!?…]")

# 句子边界两侧常见的悬挂标点，拼接后要去掉。
_EDGE_PUNCTUATION = " \t·•|—–-_:：,，、"

# 平台给源标题加的尾巴。判断条件不止「有这个后缀」——还必须与源声明的
# author 完全对得上，所以「BBC - 中文」这种真标题不会被误剥。
PLATFORM_SUFFIXES = (
    "Telegram Channel",
    "Telegram",
    "YouTube Channel",
    "YouTube",
    "Twitter",
    "X (Twitter)",
    "Bilibili",
    "微博",
    "知乎",
)


def clean_feed_title(title: str, author: str = "") -> str:
    """去掉平台拼在源标题后面的样板词。

    典型形态是「校长读报 - Telegram Channel」：前面是频道真名，后面是平台名，
    而且 author 正好等于前面那半。只有三个条件同时成立才剥，避免把
    「纽约时报 - 国际版」这类本来就带横线的标题改坏。
    """
    if not title or not author:
        return title
    for suffix in PLATFORM_SUFFIXES:
        tail = f" - {suffix}"
        if not title.endswith(tail):
            continue
        head = title[: -len(tail)].strip()
        if head and head == author.strip():
            return head
    return title


def has_meaningful_text(title: str) -> bool:
    """标题除了表情与话题标签之外，是否还有实际文字。"""
    if not title:
        return False
    if _ATTACHMENT_TITLE.match(title.strip()):
        return False
    text = _HASHTAG.sub("", _DECORATION.sub("", title))
    return bool(_SPACES.sub("", text).strip(_EDGE_PUNCTUATION))


def derive_title(text: str, *, limit: int = DERIVED_TITLE_MAX_CHARS) -> str:
    """从摘要里取一句能当标题的话。取不到就返回空串。"""
    if not text:
        return ""
    cleaned = _DECORATION.sub(" ", _HASHTAG.sub(" ", _ATTACHMENT_LEAD.sub("", text)))
    cleaned = _SPACES.sub(" ", cleaned)
    for raw_line in cleaned.splitlines():
        line = raw_line.strip(_EDGE_PUNCTUATION)
        if not line:
            continue
        candidate = _first_sentence(line, limit)
        if _has_enough_substance(candidate):
            return candidate
    return ""


def _first_sentence(line: str, limit: int) -> str:
    match = _SENTENCE_END.search(line[:limit])
    if match and match.start() + 1 >= MIN_DERIVED_CHARS:
        return line[: match.start() + 1]
    if len(line) > limit:
        return line[:limit].rstrip() + "…"
    return line


def _has_enough_substance(text: str) -> bool:
    return sum(1 for char in text if char.isalnum()) >= MIN_DERIVED_CHARS
