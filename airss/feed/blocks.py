"""把「没有段落的一整块正文」还原成真正的段落。

RSS 与网页里有两种很常见的扁平写法：

- 段落之间只有 `<br>`。Telegram 单帖是这样，关掉自动分段的各种 CMS 也是这样
  （WordPress 的 wpautop 关掉之后、论坛导出的正文、大量自建站）。
- 每段裹一层 `<div>`，全文一个 `<p>` 都没有。

这两种写法在浏览器里看着还行，因为浏览器给 `<br>` 与 `<div>` 自带换行。但首行
缩进（`text-indent`）与段间距在阅读器里挂在 `<p>` 上，搬进来就挤成一整块、缩进
完全失效。

所以这里不看来源、不认站点，只看结构：正文里一个 `<p>` 都没有，又有 `<br>`
或成片的块级包装，就走同一套切分规则。新来源不需要单独适配。
"""

from __future__ import annotations

import html as html_lib
import re

from selectolax.lexbor import LexborHTMLParser, LexborNode

# 这些块级元素自己就是一段，原样保留。再往 <p> 里塞会得到嵌套两层的段落，
# 段落间距会被算两遍。
KEPT_BLOCK_TAGS = frozenset(
    {
        "blockquote",
        "pre",
        "table",
        "ul",
        "ol",
        "dl",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "figure",
    }
)

# 只用来分组、不表达段落语义的包装层。拆开之后里面的文字与 <br> 并进同一套
# 段落切分，否则一层包装就变成一个超长段落。
FLAT_WRAPPER_TAGS = frozenset({"div", "p", "span", "section", "article", "main"})

_P_TAG = re.compile(r"<p[\s>/]", re.IGNORECASE)
_BR_TAG = re.compile(r"<br[\s>/]", re.IGNORECASE)
_DIV_TAG = re.compile(r"<div[\s>]", re.IGNORECASE)
# 纯媒体段（一张图、一个播放器）不该被包进 <p>：那会吃到一个首行缩进，
# 还会被段落间距推开。
_MEDIA_TAG = re.compile(r"<(?:img|video|audio|iframe|picture|source|svg)\b", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")


def needs_paragraph_recovery(html: str | None) -> bool:
    """这段正文是不是「平铺的一整块」，值得拆成段落。

    纯字符串预检，绝大多数正文在这里就返回 False，不会为每次打开文章付一次
    解析成本。
    """
    if not html:
        return False
    paragraphs = len(_P_TAG.findall(html))
    breaks = len(_BR_TAG.findall(html))
    # 一个 <p> 里塞满 <br>：整块仍然是一段，缩进只作用在最外层。
    if breaks >= 2 and paragraphs <= 1:
        return True
    if paragraphs:
        return False
    # 一个 <br> 也是段落分隔（Telegram 常见的两段短文就只有一个）。
    if breaks >= 1:
        return True
    # 每段一层 <div>、全文没有 <p> 的写法。
    return len(_DIV_TAG.findall(html)) >= 2


def recover_paragraphs(fragment: str) -> str:
    """把扁平正文按 `<br>` / 块级包装切成 `<p>`。只改结构，不动文字。"""
    tree = LexborHTMLParser(f"<body>{fragment}</body>")
    root = tree.body
    if root is None:
        return fragment

    blocks: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        html = "".join(buffer).strip()
        buffer.clear()
        if not html:
            return
        if _has_text(html):
            blocks.append(f"<p>{html}</p>")
        elif _MEDIA_TAG.search(html):
            blocks.append(html)
        # 只剩空标签或空白，直接丢掉

    def walk(parent: LexborNode) -> None:
        child = parent.first_child
        while child is not None:
            tag = str(child.tag or "")
            if tag == "-text":
                buffer.append(child.html or "")
            elif tag == "br":
                flush()
            elif tag in KEPT_BLOCK_TAGS:
                flush()
                blocks.append(child.html or "")
            elif tag in FLAT_WRAPPER_TAGS:
                # span 是行内的：只有它自己带 <br> 时才需要拆开参与分段，
                # 否则原样并进段落，免得丢掉行内样式（自定义表情之类）。
                if tag == "span" and child.css_first("br") is None:
                    buffer.append(child.html or "")
                else:
                    walk(child)
                    if tag != "span":
                        flush()
            else:
                buffer.append(child.html or "")
            child = child.next

    walk(root)
    flush()
    return "".join(blocks)


def _has_text(fragment: str) -> bool:
    """这段 HTML 里有没有能读的字。只用来区分纯媒体段与空段。"""
    text = _TAG.sub("", fragment)
    # 常见实体也算有字（`&nbsp;` 之外的都是真实字符）
    text = text.replace("&nbsp;", " ")
    return bool(text.strip())


# 块边界摊成空行，让下游能按段落累加截断。
_SHOW_BREAK = re.compile(
    r"(?i)<br\s*/?>|</(?:p|div|li|tr|h[1-6]|blockquote|section|article)\s*>"
)


def plain_text(fragment: str) -> str:
    """把正文 HTML 摊成纯文本，段落之间留一个空行。

    三个下游都直接把 `article_contents.text` 喂给模型：AI 摘要、批量总结、
    阅读报告。它们截断时按空行累计段落，挤成一行就只能从句子中间硬切，
    所以这里必须保住段落边界。
    """
    if not fragment:
        return ""
    spaced = _SHOW_BREAK.sub("\n\n", fragment)
    text = html_lib.unescape(_TAG.sub(" ", spaced))
    lines = (re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.split("\n"))
    return "\n\n".join(line for line in lines if line)


# 块边界换成空行再剥标签，否则整篇正文会连成一行。空行不能省：
# 摘要按段落累加截断，挤成一行就只能从句子中间硬切。
_BLOCK_END = re.compile(
    r"(?i)<(?:br|/p|/div|/li|/tr|/h[1-6]|/blockquote|/section|/article|/pre)\b[^>]*>"
)
_SPACES = re.compile(r"\s+")


def text_of_html(fragment: str | None) -> str:
    """把正文 HTML 摊成纯文本，段落之间留一个空行。

    入库时和 html 一起存一份 `article_contents.text`：AI 摘要、批量总结、
    阅读报告都直接把这一列喂给模型，只有 html 的话它们会以为这篇没有正文。
    """
    if not fragment:
        return ""
    spaced = _BLOCK_END.sub("\n\n", fragment)
    text = html_lib.unescape(_TAG.sub(" ", spaced))
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return "\n\n".join(line for line in lines if line)
