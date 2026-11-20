"""正文 HTML 消毒。

模型来自 MrRSS 的 `internal/utils/textutil/article_html.go`：不是去猜"哪些东西
危险"，而是只保留认识的标签与属性，其余一律拆掉外壳、留下文字。黑名单漏得太多
——`<svg><animate onbegin>`、`<noscript>` 二次解析（GHSA-8q87-xm7v-xv7q）、
`<iframe srcdoc>` 每隔一阵就有新写法；白名单遇到没见过的排版只会保守一点，
不会把脚本放进来。

接入点只有一个：`airss.feed.content.get_content()`。它是正文的唯一读取出口
（文章详情、AI 摘要、知识库导入、阅读报告全走它），放在这里意味着历史数据
不用重抓也会被清一遍，以后调整规则也对存量生效。

不在入库侧消毒的原因：`_save_entries_sync` 持有写锁，一次抓取最多 500 条，
每条解析一遍 HTML（约 0.2ms）会把写事务从几十毫秒拉到几百毫秒；而读侧每次
只解析用户当前打开的这两三篇。
"""

from __future__ import annotations

import html as html_lib
import logging
import re
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

log = logging.getLogger(__name__)

# 连内容一起丢掉：这些标签的子孙要么是代码（脚本、样式、模板），要么是表单
# 控件，拆掉外壳把文本留下来只会把脚本源码和 CSS 渲染到页面上。
_DROP_WITH_CONTENT = frozenset(
    {
        "script", "style", "link", "meta", "base",
        "object", "embed", "applet", "param",
        "form", "input", "button", "textarea", "select", "option", "optgroup",
        "svg", "template", "noscript", "noembed", "noframes",
        "plaintext", "xmp", "title", "annotation-xml", "head", "html",
    }
)

# 允许保留的元素。不在表里的元素拆壳保留子节点——大多数 RSS 正文的脏东西
# 是 `<font>`、`<o:p>`、`<center>` 这类排版残留，文字本身要留着。
_ALLOWED_TAGS = frozenset(
    "a abbr address article aside b bdi bdo blockquote br caption cite code col "
    "colgroup dd del details dfn div dl dt em figcaption figure footer h1 h2 h3 h4 "
    "h5 h6 header hgroup hr i img ins kbd li main mark nav ol p picture pre q rp rt "
    "ruby s samp section small source span strong sub summary sup table tbody td "
    "tfoot th thead time tr u ul var video audio track iframe "
    "math mi mn mo ms mtext mrow mfrac msqrt mroot mstyle merror mpadded mphantom "
    "mfenced menclose msub msup msubsup munder mover munderover mmultiscripts "
    "mprescripts mtable mtr mtd mspace semantics annotation".split()
)

# 所有元素都认的属性。class 单独过滤（见 _keep_class），其余原样留。
_GLOBAL_ATTRS = frozenset({"id", "title", "class"})

# 按标签放行的属性。URL 类属性的值还要再过一次协议检查。
_TAG_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href"}),
    "img": frozenset({"src", "srcset", "sizes", "alt", "width", "height", "loading", "referrerpolicy"}),
    "iframe": frozenset({"src", "width", "height", "allowfullscreen", "sandbox", "scrolling"}),
    "video": frozenset({"src", "poster", "width", "height", "controls", "preload"}),
    "audio": frozenset({"src", "controls", "preload"}),
    "source": frozenset({"src", "srcset", "sizes", "type", "media"}),
    "track": frozenset({"src", "type"}),
    "time": frozenset({"datetime"}),
    "ol": frozenset({"start", "reversed", "type"}),
    "li": frozenset({"value"}),
    "td": frozenset({"colspan", "rowspan", "width", "height"}),
    "th": frozenset({"colspan", "rowspan", "width", "height"}),
    "col": frozenset({"span", "width"}),
    "colgroup": frozenset({"span", "width"}),
    "table": frozenset({"width"}),
    "math": frozenset({"data-math"}),
}

# 允许内嵌的播放器。iframe 的内容完全不透明，只能靠域名判断：
# 不在表里的整块删掉，不能拆壳——拆出来的只是空标签，没有意义。
_EMBED_HOSTS = (
    "youtube.com",
    "youtube-nocookie.com",
    "player.vimeo.com",
    "player.bilibili.com",
)

# 懒加载真实地址的常见属性，按可靠性排序。RSS 正文没有经过
# `_absolutize_links`，微信、知乎这类源的图往往只有 data-src。
_LAZY_SRC_ATTRS = (
    "data-src",
    "data-original",
    "data-lazy-src",
    "data-actualsrc",
    "data-original-src",
    "zoomfile",
    "file",
    "data-url",
    "data-origin",
)

_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.IGNORECASE)
_DATA_IMAGE_RE = re.compile(
    r"^data:image/(?:png|gif|jpeg|jpg|webp|avif|bmp);base64,[a-z0-9+/=\s]+$",
    re.IGNORECASE,
)
# 1x1 占位图：有真实懒加载地址时该被替换掉
_PLACEHOLDER_RE = re.compile(r"^data:image/(?:gif|png);base64,", re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

_EMPTY: frozenset[str] = frozenset()

# 明确的噪音：导航、分享栏、相关阅读、评论、隐藏块。抽取阶段用它给正文容器
# 打分前清场，读取阶段再清一遍——历史数据是旧规则抽的，重抓一次要联网，
# 在读取侧兜底能让规则变化对存量正文同样生效。
#
# 这里不删 iframe：正文里的嵌入播放器（YouTube、B 站、站点自有播放器）本身就是
# iframe，早先把它当噪音整体删掉，结果是所有带视频的文章抽完只剩文字。留到
# 下面按域名决定去留——`_embed_allowed` 里有一份播放器白名单。
NOISE_SELECTORS = (
    "script",
    "style",
    "noscript",
    "form",
    "nav",
    "aside",
    "footer",
    "header",
    # 交互控件：关注、分享、举报、播放这几类按钮的文字不是正文。下面的
    # _DROP_WITH_CONTENT 本也会删 button 连内容，先在这里删能让正文容器打分
    # 时不被它们抬高（少数派一篇 300 字的文章能靠作者卡片凑到 900 字）。
    "button",
    # 源码里写着「不可见」的块。这些在浏览器里根本不会显示，丢掉原站 CSS
    # 之后它们就全冒出来了：
    #   - 少数派把作者悬浮卡片写成 role=tooltip + aria-hidden + display:none，
    #     里面是「主作者 / 关注 / 少数派成员 / 运行在 Matrix 上的机器人」；
    #   - BBC 把广告位标成 aria-hidden。
    "[hidden]",
    "[aria-hidden='true']",
    "[role='tooltip']",
    "[style*='display:none']",
    "[style*='display: none']",
    # 屏幕阅读器专用文字。BBC 把 "Article Information"、"Author,"、"Published"
    # 都塞进 VisuallyHiddenText 里，静态页面看不见；抽出来就是正文开头一段
    # 元信息，用户读到的第一屏全是它。
    "[class*='visually-hidden' i]",
    "[class*='visuallyhidden' i]",
    "[class*='sr-only']",
    ".advertisement",
    ".ads",
    ".share",
    ".social",
    ".comments",
    ".related",
    ".newsletter",
    ".author-info",
    ".author-card",
    ".share-box",
    ".social-share",
    ".post-actions",
    ".qr-code",
    ".reward",
    # 站内推荐位：BBC 的「熱讀」把别的文章的配图与标题整块插进正文中间，
    # 读者会以为那是本文内容。这类区块都带 data-e2e / data-testid 标记。
    "[data-e2e*='recommend']",
    "[data-e2e*='advert']",
    "[data-e2e*='article-links']",
    "[data-testid='byline']",
    "[data-component*='recommend']",
    "[class*='recommendation']",
    "[class*='most-read']",
    "[class*='mostread']",
    "[class*='ArticleLinksBlock']",
    "[class*='PromoList']",
    # 社交嵌入的同意墙。BBC 把 Instagram 帖子包在「允許Instagram内容 /
    # Accept and continue / 告知: BBC不對外來網站内容負責」这一整块里，没有
    # JS 就只剩这堆提示文字，既不能看帖子又把正文切断。
    "[data-e2e*='instagram-embed']",
    "[data-testid='consentBanner']",
    # 页头。文章标题我们单独渲染，正文里再来一遍就是重复。
    "[class*='article__header']",
    "[class*='post-header']",
    "[class*='entry-header']",
    # 评论区与表情反应条。少数派 Matrix 的一节新闻后面挂着
    # `<div class="comment__list">`（头像 + 一句短评，`common__comment__brief`）
    # 和 `<div class="comment__footer__wrapper">`（`emoji__reaction__list`：
    # 一串 40px 表情图，每个后面跟一个计数）。原站靠 CSS 把表情压成 16px、
    # 计数做成小字徽标；我们丢掉 CSS 后表情按 40px 撑开、计数各占一行，读者
    # 看到的是竖着排下来的一长串 emoji 和「1」「3」，把正文切成好几段。
    # 评论永远不属于正文，整块删掉。类名是少数派模板自带的，不是我们编的。
    "[class*='comment__list']",
    "[class*='comment__footer']",
    "[class*='common__comment']",
    "[class*='emoji__reaction']",
    "[class*='EmojiReaction']",
    "[class*='community__comment']",
    "[class*='btn__comment']",
    "[class*='ssCommunityIcon']",
    # 早报速览里每条标题右侧的评论数，同样只剩一个孤零零的数字。
    "[class*='abstract__item__comment']",
    # 文末的标签墙、责编署名、版权声明与「N 位派友已充电」。
    # 这些是文章的元信息（我们已经在别处渲染了来源与标题），或者纯站内运营位；
    # 抽进正文后读者会看到一串孤立的标签词和「本文责编：@某人」。
    "[class*='article__footer']",
    "[class*='article__charge']",
)

# 「相关阅读」这类小标题本身没有可依赖的 class：BBC 写成 `<div>Related stories</div>`
# 后面跟一组外链，少数派写成 `<p>相关阅读：</p>` 后面跟一组站内链接。它们的共同
# 特征是"一句短标题 + 紧随其后的链接列表"，按文本认标题、按结构认列表。
_RELATED_HEADINGS = frozenset(
    {
        "related stories",
        "related articles",
        "related reading",
        "you may also like",
        "相关阅读",
        "推荐阅读",
        "延伸阅读",
        "相关文章",
        "往期推荐",
    }
)

# 认标题时把连续空白折成一个空格、去掉末尾的冒号与箭头：
# 「相关阅读：」「Related stories」都归到同一个键。
_HEADING_TAIL_RE = re.compile(r"[\s:：»›→\u00a0]+$")
_HEADING_SPACE_RE = re.compile(r"[\s\u00a0]+")


def _heading_key(value: str) -> str:
    return _HEADING_TAIL_RE.sub("", _HEADING_SPACE_RE.sub(" ", value.strip())).lower()

# 单篇正文参与消毒的最大字符数。见 `sanitize_fragment` 里的说明。
MAX_HTML_CHARS = 1_000_000


def _truncate_for_parse(html: str, limit: int) -> str:
    """在标签边界上截断，留下完整（哪怕未闭合）的标记。

    直接 `html[:limit]` 会把 `<img src="https://…` 切成半截，解析器要么把它
    当成文本吐到页面上，要么补一个荒唐的属性。退到最后一个 "<" 之前只丢掉
    那一小段残缺标记，代价可以忽略。
    """
    head = html[:limit]
    cut = head.rfind("<")
    return head[:cut] if cut > 0 else head


def sanitize_fragment(html: str | None, base_url: str | None = None) -> str | None:
    """把一段正文 HTML 清洗成只含白名单标签与属性的片段。

    返回的始终是片段（没有 <html>/<body> 包裹），可以直接交给 `v-html`。
    纯文本（不含 "<"）原样返回，不为它付一次解析成本。

    `base_url` 给出文章自身地址时，相对链接与相对图片会被补成绝对地址。
    订阅源的 content:encoded 是原站页面的片段，里面的 `<img src="/a.png">`
    在我们这里会被解析成 `/a.png` 打到本站，`<a href="/post/2">` 会跳进
    我们自己的前端路由。整页抽取那条路已经由 `_absolutize_links` 处理过，
    RSS 直出的正文没有，补在这里。纯 `#锚点` 与 `//host/path` 不动：
    前者指文章自身的段落，后者浏览器会按当前页的 scheme 补齐。

    超过 `MAX_HTML_CHARS` 的部分先截掉再解析。消毒是纯 CPU 的同步调用，跑在
    事件循环上，实测 8MB 要 680ms——一个源把整页 HTML 塞进 content:encoded
    就能让打开这篇文章的人把整个服务卡住半秒。线上真实数据平均 6.6KB、最大
    42KB，1MB 的窗口留了二十倍余量。这里是"先截再解析"，不像 FreshRSS 那样
    解析完发现超长再回头重试：我们的消毒器只会因为补闭合标签而略微变长，
    先付一次解析的代价再退回重试没有收益。
    """
    if html is None or html == "":
        return html
    if "<" not in html:
        return html
    if len(html) > MAX_HTML_CHARS:
        log.warning("正文 HTML 超过 %d 字符，只消毒前 %d 字符", len(html), MAX_HTML_CHARS)
        html = _truncate_for_parse(html, MAX_HTML_CHARS)

    try:
        tree = LexborHTMLParser(html)
    except Exception:  # noqa: BLE001 - 解析器异常时宁可退化成纯文本
        log.exception("消毒正文 HTML 失败，按纯文本返回")
        return html_lib.escape(html)

    root = tree.body or tree.root
    if root is None:
        return ""

    # 先按选择器清掉噪声块。抽取阶段清过一遍，但存量正文是旧规则抽的：
    # 少数派的作者卡片、BBC 的「熱讀」「更多來自…內容」在库里都还在，
    # 不在这里清就得让用户手动重抓，而重抓要联网还可能失败。
    for selector in NOISE_SELECTORS:
        for node in root.css(selector):
            node.decompose()

    _drop_related_blocks(root)
    _drop_promo_tails(root)

    # 倒序处理：先动子孙再动祖先。正序时祖先先被 unwrap，其子孙节点会被
    # 重新挂到别处，后续再按旧引用操作就不一定落在期望的位置上。
    for node in reversed(list(root.css("*"))):
        tag = str(getattr(node, "tag", "") or "").lower()
        if not tag or tag == "body":
            continue
        if tag in _DROP_WITH_CONTENT:
            node.decompose()
            continue
        if tag not in _ALLOWED_TAGS:
            node.unwrap()
            continue
        _clean_element(node, tag)
        if base_url:
            _absolutize(node, tag, base_url)
        # 判断放在绝对化之后：相对地址先补成完整 URL，才有主机名可比。
        # 相对地址补的是文章自己的源，不会变成我们自己的域。
        if tag == "iframe" and not _embed_allowed(
            node.attributes.get("src") or "", base_url
        ):
            node.decompose()
            continue

    return _serialize(root)


def _is_link_list(node: LexborNode) -> bool:
    """判断一个元素是不是「只有链接」的列表。

    相关阅读区块的形状很固定：一句小标题后面跟一串链接，链接之外几乎没有
    文字。把这个特征当作删除条件，才不会把「本文提到<a>某篇报道</a>」这种
    正常段落连带删掉。
    """
    anchors = node.css("a")
    if not anchors:
        return False
    total = len(_plain(node.text(deep=True)))
    if total == 0:
        return False
    link_text = sum(len(_plain(a.text(deep=True))) for a in anchors)
    return link_text >= total * 0.8


def _drop_related_blocks(root: LexborNode) -> None:
    """删掉正文中间插入的「相关阅读」小标题与其链接列表。

    <p>相关阅读：</p><ul><li><a href="…">别的文章</a></li>…</ul>

    这类区块不带任何可依赖的 class 或 data 属性，只能按文本认标题、按结构认
    列表。标题必须自身不含链接且很短，列表必须是纯链接，两个条件同时成立才
    动手——正文里正常出现的「相关阅读」一词不会被连带删除。
    """
    for node in list(root.css("*")):
        tag = str(getattr(node, "tag", "") or "").lower()
        if not tag or tag in ("body", "html", "-text"):
            continue
        # css("a") 会把子孙里的链接也算进来；标题本身必须不含链接。
        if any(str(getattr(a, "tag", "") or "") == "a" for a in node.css("*")):
            continue
        heading = _heading_key(_plain(node.text(deep=False)))
        if heading not in _RELATED_HEADINGS:
            continue
        if len(heading) > 40:
            continue

        # 标题之后的兄弟节点：只要是纯链接列表就一起删。遇到第一段正文停手，
        # 免得把后面的正文段落误当成推荐位。
        sibling = node.next
        removed_siblings = 0
        while sibling is not None and removed_siblings < 6:
            next_sibling = sibling.next
            sib_tag = str(getattr(sibling, "tag", "") or "").lower()
            if sib_tag in ("body", "html"):
                break
            if sib_tag != "-text" and not _is_link_list(sibling):
                break
            if sib_tag == "-text" and _plain(sibling.text(deep=True)):
                break
            sibling.decompose()
            removed_siblings += 1
            sibling = next_sibling

        parent = node.parent
        node.decompose()
        if removed_siblings and parent is not None and not _plain(parent.text(deep=True)):
            if str(getattr(parent, "tag", "") or "").lower() not in ("body", "html"):
                parent.decompose()


# 站内运营尾巴：文末固定带一两句以 `>` 开头的推广语（关注小红书、下载客户端、
# 逛官方店铺）。它们没有专属 class，只能认文本。整段必须很短，避免把正文里
# 正常提到「正版软件」「官方店铺」的段落连带删掉。
_PROMO_MARKERS = (
    "少数派小红书",
    "少数派为你呈现",
    "少数派客户端",
    "少数派公众号",
    "官方店铺",
)
_PROMO_MAX_CHARS = 80


def _drop_promo_tails(root: LexborNode) -> None:
    """删掉文末的站内运营推广段落。

    少数派在每篇文章末尾固定放几句以 `>` 开头的推广语：关注它的短视频账号、
    下载应用、逛官方店铺。抽取后就是几段孤立的「> 关注…」，读者会以为是
    正文的一部分。

    判定条件：段落很短、命中推广语里的关键词、且整段以 `>` 开头。只删除命中
    的那一段，不连带其后的任何节点——正文里正常提到「正版软件」的段落既很长
    也不以 `>` 开头，不会被误伤。
    """
    for node in list(root.css("p, div, span")):
        tag = str(getattr(node, "tag", "") or "").lower()
        if not tag or tag in ("body", "html", "-text"):
            continue
        # 只认叶子段落：外层容器也会把这两句算进 text_content。
        if any(str(getattr(c, "tag", "") or "") in ("p", "div") for c in node.iter(include_text=False)):
            continue
        text = _plain(node.text(deep=True))
        if not text or len(text) > _PROMO_MAX_CHARS:
            continue
        if not text.startswith(">"):
            continue
        if not any(marker in text for marker in _PROMO_MARKERS):
            continue
        node.decompose()


def _clean_element(node: LexborNode, tag: str) -> None:
    if tag == "img":
        _promote_lazy_src(node)

    allowed = _GLOBAL_ATTRS | _TAG_ATTRS.get(tag, _EMPTY)
    for key in list(node.attrs):
        name = key.lower()
        if name != key or name not in allowed:
            del node.attrs[key]
            continue
        value = node.attrs.get(key) or ""
        if name == "class":
            kept = _keep_class(value)
            if kept:
                node.attrs[key] = kept
            else:
                del node.attrs[key]
        elif name == "href":
            if not _url_ok(value, allow_mailto=True):
                del node.attrs[key]
        elif name == "src":
            if not _url_ok(value, allow_data_image=tag == "img"):
                del node.attrs[key]
        elif name == "poster":
            if not _url_ok(value):
                del node.attrs[key]
        elif name == "srcset":
            cleaned = _safe_srcset(value)
            if cleaned:
                node.attrs[key] = cleaned
            else:
                del node.attrs[key]

    # 图片要让浏览器发 Referer（只发 origin）：少数派的图床 cdnfile.sspai.com
    # 会拦「完全没有 Referer」的请求，返回 403 变成裂图；带上任何来源都放行。
    # 这几个属性由我们决定，不接受源里的值。已经是对的就不重写：selectolax
    # 写 attr 会把它挪到末尾，重复消毒同一段 HTML 时属性顺序会一直变。
    if tag == "img":
        _force_attr(node, "loading", "lazy")
        _force_attr(node, "referrerpolicy", "strict-origin-when-cross-origin")
    elif tag == "iframe":
        _force_attr(node, "sandbox", "allow-scripts allow-same-origin allow-presentation")
        _force_attr(node, "allowfullscreen", "")
        # 关掉 iframe 自己的滚动条。播放器页面（BBC 的 av-embeds、Flourish 图表）
        # 常把播放器盒子做成比容器略大，浏览器就在四边给出原生滚动条，正文里
        # 出现上下左右四条灰条、画面被挤小。实测 Chrome 对跨域 iframe 同样认
        # 这个属性：同尺寸下 clientWidth 从 347 回到 362（少了 15px 竖向滚动条）。
        _force_attr(node, "scrolling", "no")


def _absolutize(node: LexborNode, tag: str, base_url: str) -> None:
    """把相对地址补成绝对地址。见 `sanitize_fragment` 的 base_url 说明。"""
    attrs = _TAG_ATTRS.get(tag)
    if not attrs:
        return
    for name in ("href", "src", "poster"):
        if name not in attrs:
            continue
        value = _plain(node.attributes.get(name) or "")
        if not value or _SCHEME_RE.match(value) or value.startswith(("#", "//")):
            continue
        try:
            node.attrs[name] = urljoin(base_url, value)
        except ValueError:
            continue
    if "srcset" in attrs:
        value = node.attributes.get("srcset") or ""
        if not value:
            return
        parts: list[str] = []
        for candidate in value.split(","):
            pieces = candidate.strip().split()
            if not pieces:
                continue
            url = pieces[0]
            if url and not _SCHEME_RE.match(url) and not url.startswith(("#", "//")):
                try:
                    url = urljoin(base_url, url)
                except ValueError:
                    pass
            parts.append(" ".join([url, *pieces[1:]]))
        if parts:
            node.attrs["srcset"] = ", ".join(parts)


def _promote_lazy_src(node: LexborNode) -> None:
    """把懒加载属性里的真实地址提到 src。

    RSS 正文没有走过 `_absolutize_links`，微信、知乎这类源的 `<img>` 往往只有
    data-src，src 是 1x1 占位图。不提升的话正文里只剩一片灰块。
    """
    src = _plain(node.attributes.get("src") or "")
    if src and not _PLACEHOLDER_RE.match(src) and _url_ok(src, allow_data_image=True):
        return
    for attr in _LAZY_SRC_ATTRS:
        candidate = _plain(node.attributes.get(attr) or "")
        if candidate and _url_ok(candidate, allow_data_image=True):
            node.attrs["src"] = candidate
            return


def _force_attr(node: LexborNode, name: str, value: str) -> None:
    if node.attributes.get(name) != value:
        node.attrs[name] = value


def _keep_class(value: str) -> str:
    """只留代码高亮与公式用的 class，其余（模板类名、埋点标记）丢掉。"""
    kept = [
        token
        for token in value.split()
        if token.startswith("language-") or token in ("math", "math-display")
    ]
    return " ".join(kept)


def _safe_srcset(value: str) -> str:
    kept: list[str] = []
    for candidate in value.split(","):
        parts = candidate.strip().split()
        if not parts or not _url_ok(parts[0], allow_data_image=True):
            continue
        kept.append(" ".join(parts))
    return ", ".join(kept)


def _url_ok(value: str, *, allow_mailto: bool = False, allow_data_image: bool = False) -> bool:
    text = _plain(value)
    if not text:
        return False
    if allow_data_image and _DATA_IMAGE_RE.match(text):
        return True
    match = _SCHEME_RE.match(text)
    if match is None:
        # 相对地址与 "#锚点"：没有 scheme，浏览器只会按当前源去解析
        return True
    scheme = match.group(1).lower()
    if scheme in ("http", "https"):
        return True
    return allow_mailto and scheme == "mailto"


def _embed_allowed(value: str, base_url: str | None = None) -> bool:
    """iframe 能不能留。

    两类放行：

    - 常见的第三方播放器（YouTube、Vimeo、B 站），见 `_EMBED_HOSTS`。
    - **与文章来源同源**的播放器。BBC 的 `av-embeds` 就挂在 bbc.com 自己下面，
      各家自建播放器也多在同一域名。这类不能靠外部清单枚举，只能比主机名。

    同源判断比的是文章自己的主机，不是我们的主机：`/api/...` 这种相对地址
    经 `_absolutize` 补的是文章源，仍然落在文章源里，不会指向我们自己。
    """
    text = _plain(value)
    if not text:
        return False
    try:
        host = (urlsplit(text).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if any(host == allowed or host.endswith("." + allowed) for allowed in _EMBED_HOSTS):
        return True
    if not base_url:
        return False
    try:
        article_host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return False
    if not article_host:
        return False
    return _same_site(host, article_host)


def _same_site(host: str, article_host: str) -> bool:
    """播放器是不是挂在文章自己的域名下。

    先各自去掉 `www.`（`www.bbc.com` 与 `bbc.com` 是同一站点），再允许
    播放器用文章域的子域（`player.bbc.com`）。**不放宽反向**：不能让一个
    文章去嵌父域，否则 `evil.co.uk` 里的页面能嵌任意 `*.co.uk`。
    """
    stripped = host[4:] if host.startswith("www.") else host
    target = article_host[4:] if article_host.startswith("www.") else article_host
    if stripped == target:
        return True
    # 至少要两段（`bbc.com`）才认：单调一段是 TLD，比它等于把整个后缀租出去
    return target.count(".") >= 1 and stripped.endswith("." + target)


def _plain(value: str) -> str:
    """浏览器解析 URL 前会丢掉控制字符，"java\\nscript:" 在地址栏里仍是脚本。"""
    return _CONTROL_RE.sub("", value).strip()


def _serialize(root: LexborNode) -> str:
    # 不能用 root.html：对 <body> 它会把标签本身也带上，塞进 v-html 就变成
    # 嵌套 body，浏览器会重新组织整个文档。
    parts: list[str] = []
    child = root.first_child
    while child is not None:
        parts.append(child.html or "")
        child = child.next
    return "".join(parts)


__all__ = ["MAX_HTML_CHARS", "sanitize_fragment"]
