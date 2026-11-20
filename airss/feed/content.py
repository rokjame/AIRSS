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


def extract(html: str, *, base_url: str | None = None) -> ExtractedContent | None:
    """从整页 HTML 里抽出正文。抽不出返回 None，由调用方记录错误。

    先走基于选择器打分的主路径；它只找到 <body> 这种兜底结果时，
    先让 readability 试一次——readability 能给出更干净的结构。
    两个都失败才算失败。
    """
    tree = LexborHTMLParser(html)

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
        cleaned_html = best.html or ""
        text = _normalized_text(best)
        has_images = len(best.css("img")) > 0
        if len(text) >= MIN_CONTENT_CHARS or (has_images and len(text) >= 20):
            return ExtractedContent(html=cleaned_html, text=text)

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
            return ExtractedContent(html=best.html or "", text=text)

    return None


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
    return ExtractedContent(html=root.html or summary, text=text)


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
    return {
        # html 要经过两道处理才交给前端：消毒（源里可能带 <script>/onerror）
        # 与占位盒清洗。消毒必须在最后一步，否则清洗自己写出的属性也会被削掉。
        "html": clean_stored_html(sanitize_fragment(row["html"], row["article_url"])),
        "text": row["text"],
        "source": row["source"],
        "fetched_at": row["fetched_at"],
        "error": row["error"],
    }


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
    """
    if stored is None or not stored.get("html"):
        return True
    return stored.get("source") == "excerpt"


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

    try:
        result = await fetch(url, client=client, resolver=resolver)
    except Exception as exc:  # noqa: BLE001 - 补抓失败不该冒泡到请求层
        log.info("补抓正文失败 article=%s url=%s: %s", article_id, url, exc)
        await save_content_error(db, article_id, error=str(exc) or "抓取失败", now=now)
        return await get_content(db, article_id)

    if result.status == 304 or not result.body:
        await save_content_error(db, article_id, error="目标返回空响应", now=now)
        return await get_content(db, article_id)

    page = _decode(result.body, result.content_type)

    extracted = extract(page, base_url=result.final_url)
    if extracted is None:
        await save_content_error(db, article_id, error="未能从页面中识别出正文", now=now)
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
