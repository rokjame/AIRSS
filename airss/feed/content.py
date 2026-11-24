"""正文提取与按需补抓。

入库时只有 RSS 里带的摘要或正文片段；很多源只给摘要，用户点开时需要全文。
补抓流程：请求文章链接 → 抓 HTML → 抽取正文 → 写 article_contents。

抽取用 selectolax 的 lexbor 后端（与 XPath 源共用），按常见正文容器优先级找节点，
再按文本量兜底选最"像正文"的 <article>/<div>。主路径抽不出来时再用 readability
兜一次——它在正常页面上抽得比主路径少，只适合当最后一手。
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re

import httpx
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from airss.feed.blocks import needs_paragraph_recovery, plain_text, recover_paragraphs
from airss.feed.fetch import fetch
from airss.feed.sanitize import NOISE_SELECTORS, sanitize_fragment
from airss.store.clock import Clock, to_iso
from airss.store.db import Database

log = logging.getLogger(__name__)

# 正文容器选择器。按加权打分匹配，综合段落数、文本量与正文密度选出最佳正文主体。
CONTENT_SELECTORS = (
    # 具体正文容器与富文本编辑器
    "[itemprop='articleBody']",
    "section[data-component='article-body']",
    "div[data-component='text-block']",
    "div[class*='RichTextContainer']",
    "div[class*='ArticleBody']",
    "div[class*='article-body']",
    "div[class*='story-body']",
    "div[class*='article__body']",
    "div[class*='story_body']",
    ".caas-body",
    "div.wangEditor-txt",  # 少数派等富文本正文
    ".wangEditor-txt",
    ".rich_media_content",  # 微信公众号
    "#js_content",
    ".articleWidth-content",
    ".article-content",
    ".article_content",
    ".article__content",
    ".article-body",
    ".article_body",
    ".article__body",
    ".post-content",
    ".post_content",
    ".post__content",
    ".post-body",
    ".post_body",
    ".entry-content",
    ".entry-body",
    ".content-body",
    ".content_body",
    "#article-content",
    "#article_content",
    ".Post-RichText",  # 知乎专栏
    ".RichContent-inner",
    ".blog-content-box",  # CSDN
    ".topic_content",  # V2EX
    ".post-detail",
    ".article-detail",
    ".single-content",
    ".markdown-body",
    # 宽泛语义容器
    "article .content",
    "article",
    "main article",
    "[role='main']",
    "main",
)

# 明确的噪音（导航、分享栏、相关阅读、隐藏块等）定义在 `airss.feed.sanitize`：
# 抽取时用它清场，读取时还要再清一遍。见那边的 NOISE_SELECTORS。


# 正文至少要这么多字符才认，否则认为抽失败了。中文短文章也在 100 字上下。
MIN_CONTENT_CHARS = 100

# Telegram 单帖页。正文由 JS 挂载，静态 HTML 里只有一排操作按钮（Download /
# Context / Embed / View In Channel / Copy），抓下来就是一片空白；给地址加
# embed=1 才是服务端渲染的小部件版本，正文、图片、引用都写在 HTML 里。
# 小部件把图片地址写在 style 的 background-image 里，没有 <img>。
_TELEGRAM_BG_IMAGE_RE = re.compile(
    r"""background-image\s*:\s*url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.I
)
# 小部件里不属于这条消息的部分：品牌角标、气泡尾巴、频道名与头像、引用上一条、
# 页脚（频道链接、浏览量、时间）。引用块本身也带 .tgme_widget_message_text，
# 不先删就会把上一条新闻混进正文，读者会看到两段不相关的内容。
_TELEGRAM_NOISE = (
    ".tgme_widget_message_bubble_logo",
    ".tgme_widget_message_bubble_tail",
    ".tgme_widget_message_author",
    ".tgme_widget_message_footer",
    ".tgme_widget_message_reply",
    ".tgme_widget_message_user",
    ".tgme_widget_message_link_preview",
    ".tgme_widget_message_service_message",
)
# 一条 Telegram 消息常常只有一句话。照整页的 100 字门槛会把它们全判成抽取失败。
_TELEGRAM_MIN_CHARS = 10
# 老版本抓 t.me 时唯一能拿到的文字，用来认出"存成正文的一排按钮"。
_TELEGRAM_MENU_MARKERS = ("View In Channel", "View in Channel")
# 一条消息的正文容器，只用来在媒体扫描时认出正文块。
_TELEGRAM_TEXT_CLASS = "tgme_widget_message_text"
# 老版本存的「文件」帖只有一行说明，没有图：`文件：<a href="t.me/频道/序号">名字</a>`
# 或 `文件：名字`，后者没有链接但文件名后面紧跟括号里的体积。锚点必须落在频道
# 单帖地址上，否则「据港交所文件：…」这类正常新闻也会命中。
_TELEGRAM_FILE_CARD = re.compile(
    r"文件：(?:<a\s[^>]*href=\"https?://t\.me/[^/\"\s]+/\d+\"[^>]*>|<[^>]+>)",
    re.I,
)

# 一条消息里的媒体块，按文档顺序取。图片用背景图铺；视频是 <video> 套在播放器
# 链接里；文件/语音是文档卡片；投票是选项列表。
_TELEGRAM_MEDIA_SELECTOR = (
    ".tgme_widget_message_photo_wrap, "
    ".tgme_widget_message_video_player, "
    ".tgme_widget_message_document_wrap, "
    ".tgme_widget_message_poll"
)
# 视频文件本身带 `?token=...`，那是几小时就过期的签名，写进正文等于存一个
# 明天就打不开的地址。只留封面图（固定地址）加一个回原帖的链接。
_TELEGRAM_DOC_ICON = "tgme_widget_message_document_icon"

BLOCK_TAGS = ("p", "div", "section", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote")

# 播放器外壳。不少站点（BBC、CNN、各类 WordPress 视频主题）的播放器由 JS 挂载，
# 静态 HTML 里只留一个空 div，真正的播放地址放在 JSON-LD 或接口里。抽取后这个
# 空壳什么也不剩，正文看上去就像"这段内容丢了"。
_MEDIA_PLACEHOLDER_SELECTORS = (
    "[data-simorgh-media-loader]",
    "[data-e2e*='media-player']",
    "[data-video-player]",
    "[data-audio-player]",
    "[class*='media-player']",
    "[class*='video-player']",
    "[class*='audio-player']",
)
_MEDIA_PLACEHOLDER_SELECTOR = ", ".join(_MEDIA_PLACEHOLDER_SELECTORS)

# 已经能播的元素。外壳里若已有其中之一就不动它——那是真播放器，不是空壳。
_PLAYABLE_TAGS = ("video", "audio", "iframe", "object", "embed")

# 空壳判定：去掉标记后剩不下几个字。有的站点会在 noscript 里放一句
# "你的浏览器不支持播放"，不能因为有字就当成正文段落。
_PLACEHOLDER_MAX_TEXT = 80

_LD_SCRIPT_RE = re.compile(
    r"""<script[^>]+type\s*=\s*["']application/ld\+json["'][^>]*>(.*?)</script>""",
    re.S | re.I,
)


@dataclass(frozen=True)
class ExtractedContent:
    html: str
    text: str
    # 文档型帖在 embed 页里只有文件名，取不到任何图片地址；这里给出帖子页地址，
    # 调用方可以再抓一次页面，从 og:image 拿到附件缩略图后重新抽取。
    preview_url: str | None = None


def extract(
    html: str, *, base_url: str | None = None, telegram_preview: str | None = None
) -> ExtractedContent | None:
    """从整页 HTML 里抽出正文。抽不出返回 None，由调用方记录错误。

    先走基于选择器打分的主路径；它只找到 <body> 这种兜底结果时，
    先让 readability 试一次——readability 能给出更干净的结构。
    两个都失败才算失败。

    最后统一过一遍段落还原：扁平正文（只有 `<br>` 或成片 `<div>`）在这里切成
    `<p>`，前端才有东西可套首行缩进与段间距。规则只看结构、不认站点。

    `telegram_preview` 是调用方另外取到的附件缩略图地址（见
    `_telegram_preview_image`）。只有文档型帖用得上，其他页面传了也不看。
    """
    tree = LexborHTMLParser(html)

    telegram = _extract_telegram(tree, base_url=base_url, preview=telegram_preview)
    if telegram is not None:
        return telegram

    for selector in NOISE_SELECTORS:
        for node in tree.css(selector):
            node.decompose()

    # 噪音删完之后再补播放器：补进来的 iframe 不能被下一步当成噪音删掉，
    # 而 JSON-LD 里的地址本来也不在 body 里，顺序反过来就没得补了。
    _restore_media_players(tree, html, base_url=base_url)

    best, weak = _pick_container(tree)
    if best is not None and not weak:
        _absolutize_links(best, base_url)
        _strip_aspect_boxes(best)
        text = _normalized_text(best)
        has_images = len(best.css("img")) > 0
        if len(text) >= MIN_CONTENT_CHARS or (has_images and len(text) >= 20):
            return _as_paragraphs(best.html or "", text)

    # 主路径只找到 <body>，交给 readability 试试能不能定到更精确的容器
    fallback = _extract_with_readability(html, base_url=base_url)
    if fallback is not None:
        return fallback

    if best is not None:
        _absolutize_links(best, base_url)
        _strip_aspect_boxes(best)
        text = _normalized_text(best)
        has_images = len(best.css("img")) > 0
        if len(text) >= MIN_CONTENT_CHARS or (has_images and len(text) >= 20):
            return _as_paragraphs(best.html or "", text)

    return None


def _as_paragraphs(html: str, text: str) -> ExtractedContent:
    """正文结构太扁时补出段落。绝大多数页面在这里原样返回。"""
    if not needs_paragraph_recovery(html):
        return ExtractedContent(html=html, text=text)
    return ExtractedContent(html=recover_paragraphs(html), text=text)


def telegram_widget_url(url: str) -> str | None:
    """把 Telegram 帖子地址换成服务端渲染的小部件地址。

    `https://t.me/tnews365/35794` 的静态 HTML 里没有正文——正文由
    telegram-widget.js 挂载，抓下来只有一排操作按钮。加 `?embed=1` 走的是
    另一套模板，正文、图片、引用都在服务端拼好。频道列表页 `t.me/s/xxx`
    本来就是服务端渲染，不用换。返回 None 表示这不是单帖地址。
    """
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    if (parts.hostname or "").lower() not in ("t.me", "www.t.me", "telegram.me"):
        return None
    # 频道列表页是 /s/<name>，单帖是 /<name>/<id>。带 /s/ 前缀的单帖也认。
    segments = [seg for seg in parts.path.split("/") if seg]
    if len(segments) == 3 and segments[0] == "s":
        segments = segments[1:]
    if len(segments) != 2 or not segments[1].isdigit():
        return None
    if "embed=1" in (parts.query or ""):
        return url
    return f"https://t.me/{segments[0]}/{segments[1]}?embed=1&discussion=0"


def _extract_telegram(
    tree: LexborHTMLParser, *, base_url: str | None, preview: str | None = None
) -> ExtractedContent | None:
    """抽 Telegram 小部件的单条消息。不是小部件页就返回 None。

    小部件的结构：`.tgme_widget_message` 里依次是头像、频道名、被引用的上一条、
    媒体、本条正文、页脚。只有 `.js-message_text` 是这条消息自己的内容。
    正文用 `<br>` 分段、没有 `<p>`，所以不走段落密度打分；这里把 `<br>` 换成
    段落，前端才有东西可套首行缩进。

    媒体按文档顺序穿插着重建，不能先图后文——相册帖里图片夹在几段文字中间，
    统一提到开头会读成两组不相干的内容。

    `preview` 是文档型帖附件的缩略图地址。小部件页里没有这个地址（见
    `_telegram_preview_image`），是调用方另外抓帖子页拿到的。
    """
    message = tree.css_first(".tgme_widget_message")
    if message is None:
        return None

    for selector in _TELEGRAM_NOISE:
        for node in message.css(selector):
            node.decompose()

    post = _telegram_post_url(message, base_url)
    parts: list[str] = []
    has_media = False
    needs_preview = False
    for node, kind in _telegram_blocks(message):
        if kind == "text":
            _absolutize_links(node, base_url or "https://t.me")
            parts.append(_telegram_paragraphs(node))
            continue
        # 只有「文件」形式的图片帖去取缩略图。音频附件的 og:image 是频道头像，
        # 拿它当附件预览会把一张头像放在正文里，比没有图更误导。
        if kind == "document" and not _telegram_document_is_audio(node):
            if preview:
                html = _telegram_document_html(node, post=post, preview=preview)
            else:
                html = _telegram_document_html(node, post=post)
                needs_preview = True
        else:
            html = _telegram_media_html(node, kind=kind, post=post)
        if html:
            parts.append(html)
            has_media = True

    if not parts:
        return None

    fragment = "".join(parts)
    text = _normalized_text(LexborHTMLParser(f"<body>{fragment}</body>").body) if fragment else ""
    # 纯媒体帖（只发了一段视频）没有正文，不该因为字数不够被判失败
    if not has_media and len(text) < _TELEGRAM_MIN_CHARS:
        return None
    return ExtractedContent(
        html=fragment,
        text=text,
        preview_url=post if needs_preview else None,
    )


def _telegram_paragraphs(node: LexborNode) -> str:
    """把正文里的 `<br>` 分段还原成 `<p>`。

    Telegram 的正文是一整块 div，段落之间只有 `<br>`，而首行缩进与段间距都挂在
    `<p>` 上。原样搬过来读者会看到一坨没有段落、也没有缩进的文字。

    具体切分规则在 `airss.feed.blocks`：那套规则不认站点，任何「没有段落」的
    正文都走同一条路，这里只是把当前节点交给它。
    """
    return recover_paragraphs(node.html or "")


def _inside_text_block(node: LexborNode) -> bool:
    """node 是否已经套在另一个正文容器里。

    t.me 会把正文 div 自己再套一层同名 div，`css("*")` 两层都能选中。都收就会
    把同一条消息的正文写两遍。
    """
    parent = node.parent
    while parent is not None:
        if _TELEGRAM_TEXT_CLASS in (parent.attributes.get("class") or "").split():
            return True
        parent = parent.parent
    return False


def _telegram_blocks(message: LexborNode) -> Iterator[tuple[LexborNode, str]]:
    """按文档顺序吐出正文节点与媒体节点。

    用 `css("*")` 遍历而不是 `iter()`：后者只给直接子节点，而正文与媒体都嵌在
    气泡的几层包装里。嵌套的同名正文容器只取最外层一次。
    """
    for node in message.css("*"):
        classes = (node.attributes.get("class") or "").split()
        if _TELEGRAM_TEXT_CLASS in classes:
            if not _inside_text_block(node):
                yield node, "text"
            continue
        kind = _telegram_media_kind(classes)
        if kind is not None and not _inside_text_block(node):
            yield node, kind


def _telegram_media_kind(classes: list[str]) -> str | None:
    for kind, name in (
        ("photo", "tgme_widget_message_photo_wrap"),
        ("video", "tgme_widget_message_video_player"),
        ("document", "tgme_widget_message_document_wrap"),
        ("poll", "tgme_widget_message_poll"),
    ):
        if name in classes:
            return kind
    return None


def _telegram_post_url(message: LexborNode, base_url: str | None) -> str | None:
    """这条消息在原站点的地址，用来给媒体块挂一个"回原帖"的入口。"""
    data_post = (message.attributes.get("data-post") or "").strip()
    if data_post:
        host = urlsplit(base_url or "").netloc or "t.me"
        return f"https://{host}/{data_post}"
    if base_url:
        return base_url.split("?", 1)[0]
    return None


def _telegram_media_html(node: LexborNode, *, kind: str, post: str | None) -> str:
    """把一块媒体重建成前端能渲染的 HTML。"""
    if kind == "photo":
        src = _telegram_photo_src(node)
        # 图片不包链接：包了之后点图会跳去外站，而正文图片的默认行为是
        # 打开灯箱（ArticleReader 的 onContentClick 只看 target 是不是 IMG）。
        if src:
            return f'<figure><img src="{html_lib.escape(src, quote=True)}" alt=""></figure>'
        return ""

    if kind == "video":
        # 视频文件本身是带几小时有效期的签名地址，存进正文明天就打不开；
        # 封面图地址是固定的，留着当海报，播放交给原帖。
        thumb = node.css_first(".tgme_widget_message_video_thumb")
        src = _telegram_photo_src(thumb) if thumb is not None else None
        return _telegram_figure(src, post=post, caption="视频 · 打开原帖播放") if src else ""

    if kind == "document":
        return _telegram_document_html(node, post=post)

    # 投票：选项结构各版本不一，把问题和选项当一段文字留下即可
    text = _normalized_text(node)
    return f"<p>投票：{html_lib.escape(text)}</p>" if text else ""


def _telegram_figure(src: str, *, post: str | None, caption: str = "") -> str:
    """海报式媒体块：图可点回原帖，下面是说明。

    只用于视频这类「正文里放不了原件」的媒体。普通图片不要走这里——包了
    链接之后点图会跳外站，正文图片该打开的是灯箱。
    """
    img = f'<img src="{html_lib.escape(src, quote=True)}" alt="">'
    if post:
        img = f'<a href="{html_lib.escape(post, quote=True)}">{img}</a>'
    cap = f"<figcaption>{html_lib.escape(caption)}</figcaption>" if caption else ""
    return f"<figure>{img}{cap}</figure>"


def _telegram_document_is_audio(node: LexborNode) -> bool:
    """这条附件是音频还是文件。

    音频帖的 og:image 是频道头像（Telegram 不给音频画波形封面），拿它当附件
    预览会在正文里插一张频道头像，比没有图更误导，所以音频一律不去取缩略图。
    """
    icon = node.css_first(f".{_TELEGRAM_DOC_ICON}")
    if icon is None:
        return False
    return "audio" in (icon.attributes.get("class") or "").split()


def _telegram_document_html(
    node: LexborNode, *, post: str | None, preview: str | None = None
) -> str:
    """文件/语音卡片：有缩略图就按图片渲染，没有才退成一行说明。

    Telegram 以「文件」形式发的图片，小部件页里只有文件名和大小，没有
    `document_thumb`；缩略图只在帖子页的 `og:image` 里，要由调用方另抓一次
    传进来（见 `_telegram_preview_image`）。拿到就按普通图片渲染成 `<figure>`，
    读者看到的就是附件本身；拿不到才退回一行说明，并把去原帖的入口留在
    同一个句子里——只留一行「文件：xxx.jpg」很像图片加载失败。

    真正的附件地址是带有效期的签名链接，存进正文明天就打不开，所以任何
    情况下都不写原文件地址。
    """
    title_node = node.css_first(".tgme_widget_message_document_title")
    extra_node = node.css_first(".tgme_widget_message_document_extra")
    title = _normalized_text(title_node) if title_node is not None else ""
    extra = _normalized_text(extra_node) if extra_node is not None else ""
    if not title:
        title = "附件"
    label = "音频" if _telegram_document_is_audio(node) else "文件"
    name = html_lib.escape(title)
    tail = f"（{html_lib.escape(extra)}）" if extra else ""

    link = f'<a href="{html_lib.escape(post, quote=True)}">{name}</a>' if post else name
    caption = f"{label}：{link}{tail}"

    if preview:
        # 图片外层不包 <a>：正文图片的默认行为是点开灯箱，包了链接会跳去外站。
        # 去原帖的入口放在说明里的文件名上，和没有缩略图时的写法一致。
        # 缩略图是 Telegram 给的 320px 上限，看不清时正好点文件名去原帖。
        src = html_lib.escape(preview, quote=True)
        return f'<figure><img src="{src}" alt=""><figcaption>{caption}</figcaption></figure>'

    # 只有帖子页没给出 og:image 时才会走到这里。这时不能声称「网页端不提供
    # 预览」——预览是有的，只是这次没取到；直接给去原帖的入口就够。
    # 用 figcaption 而不是 <p>：这是对一份缺失附件的说明，不该按正文字号去读，
    # 阅读器里 figcaption 已有更小更淡的样式。也刻意不套空的 <img>——空 src
    # 只会渲染成破图，比不写更糟。
    hint = "点文件名可去原帖查看" if post else ""
    suffix = f" · {hint}" if hint else ""
    return f"<figure><figcaption>{caption}{suffix}</figcaption></figure>"


_TELEGRAM_OG_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_TELEGRAM_OG_IMAGE_REVERSED_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    re.IGNORECASE,
)


def _telegram_preview_image(html: str) -> str | None:
    """从 Telegram 帖子页里取附件缩略图地址。

    帖子页没有正文（`tgme_widget_message` 出现 0 次），只有 og:meta，所以
    这里不做 DOM 解析，直接找 meta 标签——属性顺序两种写法都存在，各试一次。
    """
    for pattern in (_TELEGRAM_OG_IMAGE_RE, _TELEGRAM_OG_IMAGE_REVERSED_RE):
        match = pattern.search(html)
        if match is not None:
            src = html_lib.unescape(match.group(1)).strip()
            if src.startswith(("http://", "https://")):
                return src
    return None


def _telegram_photo_src(photo: LexborNode) -> str | None:
    """从 `style="background-image:url('...')"` 里取图片地址。"""
    style = photo.attributes.get("style") or ""
    match = _TELEGRAM_BG_IMAGE_RE.search(style)
    if match is None:
        return None
    src = match.group(2).strip()
    return src or None


def is_telegram_menu_text(text: str | None) -> bool:
    """判断库里存的正文是不是 Telegram 页面那排操作按钮。

    老版本抓 `t.me/<channel>/<id>` 时静态页只有 JS 空壳，唯一能凑够 100 字的
    就是 Download / Context / Embed / View In Channel / Copy 这排按钮，于是
    被当成"提取成功"存了下来。这些条目得强制重抓，否则用户永远看着空白。
    """
    if not text:
        return False
    return any(marker in text for marker in _TELEGRAM_MENU_MARKERS)


def _extract_with_readability(html: str, *, base_url: str | None) -> ExtractedContent | None:
    """自适应抽取兜底。只在主路径失败时进来。

    readability 会把模板文字（"Follow us"、"Matrix 首页推荐"）当正文开头，
    正文长度也只有主路径的 0.86~0.94 倍，所以不能当首选。
    """
    try:
        from readability import Document
    except ImportError:  # pragma: no cover - 缺依赖时降级
        log.warning("readability 未安装，跳过兜底抽取")
        return None

    try:
        summary = Document(html).summary(html_partial=True)
    except Exception as exc:  # noqa: BLE001 - 第三方解析器什么都可能抛
        log.info("readability 兜底抽取失败: %s", exc)
        return None
    if not summary:
        return None

    tree = LexborHTMLParser(summary)
    root = tree.body or tree.root
    if root is None:
        return None
    _absolutize_links(root, base_url)
    _strip_aspect_boxes(root)
    text = _normalized_text(root)
    if len(text) < MIN_CONTENT_CHARS:
        return None
    return _as_paragraphs(root.html or summary, text)


def _restore_media_players(
    tree: LexborHTMLParser, raw_html: str, *, base_url: str | None
) -> None:
    """把 JS 播放器留下的空壳换成真能播的 iframe。

    处理两类页面：

    1. 静态 HTML 里本来就写着 `<video>` / `<iframe>` 的：什么都不用做，
       它们已经在树里了。
    2. 播放器是 JS 挂载的：壳子是空的，地址只在 JSON-LD 的 `VideoObject` /
       `AudioObject` 里（BBC 用的就是这套）。这种把它换成一个 iframe 指向
       `embedUrl`，前端就能播。

    只在页面确实有媒体对象时才补；没有 JSON-LD 的页面完全不受影响。
    """
    placeholders = _outermost(tree.css(_MEDIA_PLACEHOLDER_SELECTOR))
    if not placeholders:
        return
    # 已经有能播的东西就别再插一个，否则同一段视频会出现两次。
    if any(_has_playable(node) for node in placeholders):
        return

    media = _json_ld_media(raw_html)
    if media is None:
        return

    kind, url = media
    src = _absolute_url(url, base_url)
    if src is None:
        return

    # 只替换第一个：一篇文章通常只有一个主媒体，补多个会打乱阅读位置。
    target = placeholders[0]
    tag = "audio" if kind == "audio" else "video"
    iframe = LexborHTMLParser(f'<body><iframe src="{html_lib.escape(src, quote=True)}"></iframe></body>')
    node = iframe.body.first_child if iframe.body is not None else None
    if node is None:
        return
    node.attrs["loading"] = "lazy"
    node.attrs["allowfullscreen"] = ""
    if tag == "audio":
        # 音频没有画面，给个低高度免得占掉半屏
        node.attrs["height"] = "80"
    target.replace_with(node)


def _outermost(nodes: list[LexborNode]) -> list[LexborNode]:
    """只留最外层。

    同一个播放器往往同时命中三四个选择器（BBC 的壳子既匹配
    `[data-simorgh-media-loader]` 又匹配 `[class*='media-player']`），
    而且祖先与子孙都会被命中。全换一遍会插出好几个 iframe。
    """
    kept: list[LexborNode] = []
    for node in nodes:
        if any(_contains(ancestor, node) for ancestor in kept):
            continue
        kept.append(node)
    return kept


def _contains(ancestor: LexborNode, node: LexborNode) -> bool:
    """`node` 是不是 `ancestor` 的后代。

    先比 mem_id：绝大多数情况直接命中。不同来源的节点 mem_id 未必可比，
    再退回沿 parent 上溯。距离都很短（正文层级不超过十几层），够用。
    """
    if ancestor.mem_id == node.mem_id:
        return True
    current = node.parent
    while current is not None:
        if current.mem_id == ancestor.mem_id:
            return True
        current = current.parent
    return False


def _has_playable(node: LexborNode) -> bool:
    for tag in _PLAYABLE_TAGS:
        if node.css(tag):
            return True
    return False


def _json_ld_media(raw_html: str) -> tuple[str, str] | None:
    """从 JSON-LD 里找 `VideoObject` / `AudioObject` 的播放地址。

    返回 `(kind, url)`，`kind` 是 `"video"` 或 `"audio"`。优先 `embedUrl`
    （可直接放进 iframe），没有再看 `contentUrl`（裸媒体文件，浏览器能直接播）。
    """
    for block in _iter_json_ld(raw_html):
        for node in _iter_ld_nodes(block):
            kinds = _ld_types(node)
            if not kinds & {"VideoObject", "AudioObject"}:
                continue
            for key in ("embedUrl", "embedURL", "contentUrl"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    kind = "audio" if "AudioObject" in kinds else "video"
                    return kind, value.strip()
    return None


def _iter_json_ld(raw_html: str) -> Iterator[object]:
    """逐块解析页面里的 JSON-LD。

    单块解析失败就跳过——SEO 插件生成的坏 JSON 很常见，不该拖累整页。
    """
    for match in _LD_SCRIPT_RE.finditer(raw_html):
        payload = match.group(1).strip()
        if not payload:
            continue
        try:
            yield json.loads(payload)
        except (ValueError, TypeError):
            continue


def _iter_ld_nodes(data: object) -> Iterator[dict]:
    """展开 JSON-LD 里的所有对象。

    结构有三种：单个对象、对象数组、以及 `{"@graph": [...]}`。三种都要走。
    """
    if isinstance(data, list):
        for item in data:
            yield from _iter_ld_nodes(item)
        return
    if not isinstance(data, dict):
        return
    yield data
    graph = data.get("@graph")
    if isinstance(graph, list):
        for item in graph:
            yield from _iter_ld_nodes(item)


def _ld_types(node: dict) -> set[str]:
    kind = node.get("@type")
    if isinstance(kind, str):
        return {kind}
    if isinstance(kind, list):
        return {item for item in kind if isinstance(item, str)}
    return set()


def _absolute_url(value: str, base_url: str | None) -> str | None:
    """把 JSON-LD 里的地址补全并与正文同源校验。

    只接受 http/https，且必须能确定主机名——JSON-LD 是页面自己写的，
    非技术作者完全可能填一个相对路径。`javascript:` 之类的一律拒绝，
    消毒那边还会再挡一次，这里先挡是为了不留垃圾节点。
    """
    if not value:
        return None
    url = urljoin(base_url, value) if base_url else value
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return url


def _pick_container(tree: LexborHTMLParser) -> tuple[LexborNode | None, bool]:
    """选正文容器。返回值第二项为 True 表示这只是 <body> 兜底，不够精确。"""
    best_node: LexborNode | None = None
    best_score: int = -1

    # 1. 优先扫描语义选择器，评估段落密度与真实文本量
    for selector in CONTENT_SELECTORS:
        for node in tree.css(selector):
            text = _normalized_text(node)
            char_count = len(text)
            if char_count < MIN_CONTENT_CHARS:
                continue

            paragraphs = node.css("p")
            p_count = len(paragraphs)
            p_text_sum = sum(len(_normalized_text(p)) for p in paragraphs)

            # 得分算法：综合字符量、段落数加权与段落正文丰富度，
            # 避免只有一两句引言或侧栏推荐的短容器抢占真正的长文正文容器
            score = char_count + p_count * 150 + p_text_sum
            if score > best_score:
                best_score = score
                best_node = node

    # 若命中高质量正文容器（包含多段或文本量充足），直接返回
    if best_node is not None and best_score >= 250:
        return best_node, False

    # 2. 段落密度兜底：按段落集合密度找最像正文的核心块
    candidates: list[tuple[int, LexborNode]] = []
    for node in tree.css("div, section, td, article, main"):
        paragraphs = node.css("p")
        if len(paragraphs) < 2:
            continue
        p_text_sum = sum(len(_normalized_text(p)) for p in paragraphs)
        if p_text_sum >= MIN_CONTENT_CHARS:
            score = p_text_sum + len(paragraphs) * 120
            candidates.append((score, node))

    if candidates:
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        top_candidate_score, top_candidate_node = candidates[0]
        if top_candidate_score > best_score:
            return top_candidate_node, False

    if best_node is not None:
        return best_node, False

    body = tree.body
    if body is not None and len(_normalized_text(body)) >= MIN_CONTENT_CHARS:
        return body, True
    return None, False


def _normalized_text(node: LexborNode) -> str:
    """取可见文本并把连续空白折成一个空格。

    selectolax 的 .text() 已经忽略 script/style 内容，但仍会保留原始换行与缩进，
    直接算长度会把缩进当成正文。
    """
    return re.sub(r"\s+", " ", node.text(separator=" ", strip=True)).strip()


_LAZY_SRC_ATTRS = (
    "data-src",
    "data-original",
    "data-original-src",
    "data-actualsrc",
    "data-lazy-src",
    "data-url",
    "data-origin",
)

# 用 padding 百分比撑出的等高占位盒。原站靠配套 CSS 让里面的 <img> 绝对定位
# 填满盒子，我们只保留 HTML、丢掉那份 CSS，百分比 padding 就变成图片下方的
# 一整块空白（BBC 每张图下面能空出 500px 以上）。
_ASPECT_PADDING = re.compile(
    r"padding(?:-top|-bottom|-left|-right)?\s*:\s*[\d.]+%", re.IGNORECASE
)
_ASPECT_PADDING_DECL = re.compile(
    r"\s*padding(?:-top|-bottom|-left|-right)?\s*:\s*[\d.]+%\s*;?", re.IGNORECASE
)


def _strip_aspect_boxes(root: LexborNode) -> None:
    """删掉媒体容器上的百分比 padding。

    只处理同时满足「style 里有百分比 padding」与「节点内有图片/视频」的元素：
    纯文本块用百分比 padding 留白是正常的排版意图，删掉会破坏布局；
    而图片占位盒的 padding 在我们的渲染环境里没有任何作用，只会撑出空白。
    """
    for node in root.css("[style]"):
        style = node.attributes.get("style") or ""
        if not _ASPECT_PADDING.search(style):
            continue
        # 有媒体才动手。check 用 any() 短路，避免对每个节点都跑完五种选择器。
        if not any(node.css(tag) for tag in ("img", "video", "iframe", "picture", "svg")):
            continue
        # 保留同一 style 里的其它声明（overflow:hidden、color 之类它们仍可能需要）
        rest = _ASPECT_PADDING_DECL.sub(";", style)
        rest = re.sub(r";{2,}", ";", rest).strip().strip(";").strip()
        if rest:
            node.attrs["style"] = rest
        else:
            del node.attrs["style"]


def _absolutize_links(node: LexborNode, base_url: str | None) -> None:
    """把相对链接补成绝对地址，并加上防盗链保护与懒加载属性。"""
    if not base_url:
        return
    for img in node.css("img"):
        for attr in _LAZY_SRC_ATTRS:
            value = img.attributes.get(attr)
            if value:
                img.attrs["src"] = urljoin(base_url, value)
                break
        src = img.attributes.get("src")
        if src:
            img.attrs["src"] = urljoin(base_url, src)
        # 懒加载占位图常把真实地址放在 data-src；
        # LexborAttributes 没有删除接口，改成把占位属性指回真实地址，前端不会误用
        final_src = img.attrs.get("src", "")
        for attr in _LAZY_SRC_ATTRS:
            if attr in img.attributes:
                img.attrs[attr] = final_src
        # 少数派（cdnfile.sspai.com）这类图床只拦「完全没有 Referer」的请求：
        # 不带 Referer 一律 403，带上任何来源（哪怕别的站点）都正常放行。
        # 所以这里必须让浏览器照常发 Referer（只发 origin），
        # 早先写的 no-referrer 正好命中它的拦截条件，图片全成裂图。
        img.attrs["loading"] = "lazy"
        img.attrs["referrerpolicy"] = "strict-origin-when-cross-origin"

    for tag, attr in (("a", "href"), ("video", "src"), ("source", "src"), ("audio", "src")):
        for node_ in node.css(tag):
            value = node_.attributes.get(attr)
            if value:
                node_.attrs[attr] = urljoin(base_url, value)


async def get_content(db: Database, article_id: int) -> dict[str, object] | None:
    row = await db.fetch_one(
        """
        SELECT c.html, c.text, c.source, c.fetched_at, c.error, a.url AS article_url
        FROM article_contents c JOIN articles a ON a.id = c.article_id
        WHERE c.article_id = ?
        """,
        (article_id,),
    )
    if row is None:
        return None
    # 相对地址必须以文章自身地址为基准。订阅源直出的 content:encoded 是原站
    # 页面的片段，`<img src="/a.png">` 在浏览器里会解析成我们自己的 /a.png。
    # 整页抽取那条路（_absolutize_links）已经处理过，这里补上 RSS 直出这条。
    # 跟着一起 JOIN 出来而不是再查一次：批量报告会连着调几十次。
    html = clean_stored_html(sanitize_fragment(row["html"], row["article_url"]))
    body_html = _as_paragraph_html(html)
    return {
        # html 要经过两道处理才交给前端：消毒（源里可能带 <script>/onerror）
        # 与占位盒清洗。消毒必须在最后一步，否则清洗自己写出的属性也会被削掉。
        # 段落还原放在最后：老数据里扁平的一整块（`<br>` 分行、每段一层 `<div>`）
        # 读取时就能补出段落，不必等重抓。规则只看结构，见 airss.feed.blocks。
        "html": body_html,
        # 老数据入库时只写了 html，text 列是空的（v9 之前 store 只写三列）。
        # 在这里补算，AI 摘要 / 批量总结 / 阅读报告就不用为历史文章重新联网抓一遍。
        "text": row["text"] or _text_of_html(body_html),
        "source": row["source"],
        "fetched_at": row["fetched_at"],
        "error": row["error"],
    }


def _text_of_html(html: str | None) -> str | None:
    """把正文 HTML 摊成纯文本，段落之间留空行。"""
    if not html:
        return None
    return plain_text(str(html)) or None


def _as_paragraph_html(html: str | None) -> str | None:
    """正文结构太扁时补出段落。绝大多数正文在这里原样返回。"""
    if not needs_paragraph_recovery(html):
        return html
    return recover_paragraphs(str(html))


def clean_stored_html(html: str | None) -> str | None:
    """读取时清掉入库 HTML 里的图片空白诱因。

    抽取流程已经会清一遍，这里再清一遍是为了老数据：v9 之前入库的正文
    都带着 BBC 那种 `padding-bottom:56%` 占位盒，用户不重新提取就一直是空白。
    放在读取侧而不是写成一次性脚本，是因为抽取规则以后还可能调整，
    读取侧兜底能让规则变化对历史数据同样生效。

    纯字符串预检先短路：只有同时出现 "%" 与 "padding" 才值得解析，
    绝大多数正文在这里就返回了，不会为每次打开文章付一次解析成本。
    """
    if not html or "%" not in html or "padding" not in html:
        return html
    if not _ASPECT_PADDING.search(html):
        return html
    try:
        tree = LexborHTMLParser(html)
    except Exception:  # noqa: BLE001 - 清洗失败不该让文章打不开
        log.exception("清洗正文 HTML 失败，按原样返回")
        return html
    root = tree.body or tree.root
    if root is None:
        return html
    _strip_aspect_boxes(root)
    # 不能用 root.html：LexborNode.html 对 <body> 会把标签本身也带上，
    # 再塞进 v-html 就变成嵌套的 body，浏览器会重新组织整个文档。
    parts: list[str] = []
    child = root.first_child
    while child is not None:
        parts.append(child.html or "")
        child = child.next
    return "".join(parts)


def needs_full_text(stored: dict[str, object] | None) -> bool:
    """正文是否值得再去原网页抓一次。

    source 的取值含义：
    - `fetch`：从原网页抓到的全文，最可信，不再重复抓。
    - `feed`：订阅源自己给了长文（content:encoded），也没必要抓。
    - `excerpt`：订阅源只给了摘要，需要补抓。

    两类例外必须重抓，即使 source 是 `fetch`：

    1. 老版本把 Telegram 页面的操作按钮当正文存了下来：内容只有一排
       Download / Context / Embed。
    2. Telegram 的「文件」帖只存下了文件名，没有图。附件的缩略图在帖子页的
       og:image 里，是后来才接上的能力，此前抓的 100 多篇都没有图，重抓一次
       就能补上。判断依据是「文件：」后面紧跟 t.me 链接——正文里顺口提到
       「据港交所文件：…」的普通帖子不会命中，那种后面跟的是正文而不是链接。
       音频帖不算：它没有附件缩略图，重抓也变不出图，只会白跑一趟。

    「正文没有段落」不算在内：段落还原在读取侧做（见 `blocks.py`），老数据不用
    联网重抓就能补出段落。
    """
    if stored is None or not stored.get("html"):
        return True
    if is_telegram_menu_text(str(stored.get("text") or "")):
        return True
    if stored.get("source") == "excerpt":
        return True
    return _is_legacy_file_card(str(stored.get("html") or ""))


# 「文件」帖的正文一般就一两行说明，最长的一篇 406 字。放宽到 600 字
# （与 EXCERPT_MAX_CHARS 同量级）仍能兜住，又不至于把带着附件链接的长文也算进来。
_TELEGRAM_CAPTION_MAX_CHARS = 600


def _is_legacy_file_card(html: str) -> bool:
    """正文是不是老版本存的「文件」帖：只有文件名，没有图。

    有四种历史写法，都要补图：
    - `<p>文件：<a href="t.me/...">名字</a>（体积）</p>`：2026-11 之前抓的，
      当时以为网页端拿不到附件预览。有 107 篇。
    - `<figure><figcaption>…网页端不提供预览…</figcaption></figure>`：修到一半时的
      错误结论，有 8 篇。「不提供预览」这句话只出现在那一版，是个可靠的标记，
      换成新写法后这句就没了，不会反复重抓。

    补过之后正文里一定有 `<img>`（取到缩略图）或 `<figure>`（没取到，退化成附件
    卡片）——两种都直接返回 False，否则缩略图取不到时会每次打开都重抓一遍。
    """
    if "不提供预览" in html:
        return True
    if "<img" in html or "<figure" in html:
        return False
    if len(plain_text(html)) > _TELEGRAM_CAPTION_MAX_CHARS:
        return False
    return _TELEGRAM_FILE_CARD.search(html) is not None


async def article_url(db: Database, article_id: int) -> str | None:
    row = await db.fetch_one("SELECT url FROM articles WHERE id = ?", (article_id,))
    return str(row["url"]) if row and row["url"] else None


async def save_content(
    db: Database,
    article_id: int,
    *,
    html: str,
    text: str,
    source: str,
    now: Clock,
) -> None:
    await db.execute(
        """
        INSERT INTO article_contents (article_id, html, text, source, fetched_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(article_id) DO UPDATE SET
            html       = excluded.html,
            text       = excluded.text,
            source     = excluded.source,
            fetched_at = excluded.fetched_at,
            error      = NULL
        """,
        (article_id, html, text, source, to_iso(now.now())),
    )


async def save_content_error(db: Database, article_id: int, *, error: str, now: Clock) -> None:
    # 失败也要留一行，否则每次打开都会重试一次外部请求
    await db.execute(
        """
        INSERT INTO article_contents (article_id, html, text, source, fetched_at, error)
        VALUES (?, NULL, NULL, 'fetch', ?, ?)
        ON CONFLICT(article_id) DO UPDATE SET error = excluded.error
        """,
        (article_id, to_iso(now.now()), error[:500]),
    )


async def fetch_full_content(
    db: Database,
    article_id: int,
    *,
    now: Clock,
    force: bool = False,
    client: httpx.AsyncClient | None = None,
    resolver: object = None,
) -> dict[str, object] | None:
    """按需补抓全文。已经拿到可信全文且未指定 force 时直接返回缓存结果。"""
    existing = await get_content(db, article_id)
    if not force and not needs_full_text(existing):
        return existing

    url = await article_url(db, article_id)
    if not url:
        await save_content_error(db, article_id, error="文章没有链接，无法补抓正文", now=now)
        return await get_content(db, article_id)

    # Telegram 帖子页是 JS 空壳，抓 embed 版才有正文。original 留着报错时提示原地址。
    target = telegram_widget_url(url) or url
    try:
        result = await fetch(target, client=client, resolver=resolver)
    except Exception as exc:  # noqa: BLE001 - 补抓失败不该冒泡到请求层
        log.info("补抓正文失败 article=%s url=%s: %s", article_id, target, exc)
        await save_content_error(db, article_id, error=str(exc) or "抓取失败", now=now)
        return await get_content(db, article_id)

    if result.status == 304 or not result.body:
        await save_content_error(db, article_id, error="目标返回空响应", now=now)
        return await get_content(db, article_id)

    page = _decode(result.body, result.content_type)

    extracted = extract(page, base_url=result.final_url)
    if extracted is not None and extracted.preview_url:
        # 文档型帖：小部件页只给了文件名，附件的缩略图在帖子页的 og:image 里。
        # 这一跳是锦上添花——失败就保留附件卡片，不能把整次补抓判成失败。
        preview = await _fetch_telegram_preview(
            extracted.preview_url, client=client, resolver=resolver
        )
        if preview:
            with_preview = extract(
                page, base_url=result.final_url, telegram_preview=preview
            )
            if with_preview is not None:
                extracted = with_preview

    if extracted is None:
        await save_content_error(
            db,
            article_id,
            error=f"未能从页面中识别出正文（{target}）",
            now=now,
        )
        return await get_content(db, article_id)

    await save_content(
        db,
        article_id,
        html=extracted.html,
        text=extracted.text,
        source="fetch",
        now=now,
    )
    return await get_content(db, article_id)


async def _fetch_telegram_preview(
    post: str,
    *,
    client: httpx.AsyncClient | None,
    resolver: object,
) -> str | None:
    """抓 Telegram 帖子页，取附件缩略图地址。任何失败都返回 None。

    帖子页没有正文（`tgme_widget_message` 出现 0 次），只有 og:meta，所以
    这里不做正文抽取，只找 meta 标签。

    这一步是锦上添花：正文已经在上一跳拿到了，缩略图取不到就让正文保持
    「只有文件名」的降级形态，不该因为多抓一次失败把整篇标成错误。
    """
    try:
        result = await fetch(post, client=client, resolver=resolver)
    except Exception as exc:  # noqa: BLE001 - 缩略图取不到不影响正文
        log.info("取 Telegram 附件缩略图失败 url=%s: %s", post, exc)
        return None
    if result.status == 304 or not result.body:
        return None
    return _telegram_preview_image(_decode(result.body, result.content_type))


# 页面里声明的字符集：<meta charset="gb2312"> 或 <meta http-equiv=... content="text/html; charset=gbk">
_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w-]+)""", re.I)


def _decode(body: bytes, content_type: str) -> str:
    """按可靠程度依次尝试：BOM → Content-Type 头 → 页面 meta → chardet → utf-8。

    BOM 最可信，浏览器也优先认它。头部和 meta 都可能写错（不少中文站点头部
    声明 utf-8、内容却是 GBK，直接按头部解会得到整页 U+FFFD），所以先试着解，
    解出一堆替换字符就换下一个候选。
    """
    for bom, charset in (
        (b"\xef\xbb\xbf", "utf-8-sig"),
        (b"\xff\xfe", "utf-16-le"),
        (b"\xfe\xff", "utf-16-be"),
    ):
        if body.startswith(bom):
            return body.decode(charset, errors="replace")

    candidates = [_charset_of(content_type)]
    meta = _META_CHARSET.search(body[:4096])
    if meta:
        try:
            candidates.append(meta.group(1).decode("ascii"))
        except UnicodeDecodeError:
            pass
    candidates.append("utf-8")

    seen: set[str] = set()
    for candidate in candidates:
        if not candidate:
            continue
        charset = _canonical_charset(candidate)
        if charset is None or charset in seen:
            continue
        seen.add(charset)
        try:
            text = body.decode(charset, errors="replace")
        except LookupError:
            continue
        if _looks_garbled(text):
            continue
        return text

    # 声明的编码全都不靠谱，交给统计嗅探
    detected = _detect_charset(body)
    if detected:
        try:
            return body.decode(detected, errors="replace")
        except LookupError:
            pass
    return body.decode("utf-8", errors="replace")


def _canonical_charset(name: str) -> str | None:
    """把声明里的字符集名收敛到 Python 认识的编解码器。

    gb2312/gbk 的声明很常见，但页面里往往混着超出这两个字符集的字，
    按 gb18030（它们的超集）解才不会丢字。
    """
    lowered = name.strip().strip("\"'").lower()
    if not lowered:
        return None
    if lowered in {"gb2312", "gbk", "gb_2312-80", "x-gbk", "gb18030"}:
        return "gb18030"
    if lowered in {"utf8", "utf-8"}:
        return "utf-8"
    return lowered


def _looks_garbled(text: str) -> bool:
    """替换字符占比过高说明解错了编码。

    正常页面偶尔也有孤立 U+FFFD，但成片出现必然是编解码器选错。
    """
    if not text:
        return False
    sample = text[:8000]
    return sample.count("\ufffd") / len(sample) > 0.01


def _detect_charset(body: bytes) -> str | None:
    try:
        from charset_normalizer import from_bytes
    except ImportError:  # pragma: no cover - 缺依赖时放弃嗅探
        return None
    try:
        result = from_bytes(body).best()
    except Exception:  # noqa: BLE001
        return None
    if result is None or result.encoding is None:
        return None
    return _canonical_charset(result.encoding)


def _charset_of(content_type: str) -> str | None:
    for part in content_type.split(";"):
        part = part.strip()
        if part.lower().startswith("charset="):
            return part.split("=", 1)[1].strip().strip('"')
    return None
