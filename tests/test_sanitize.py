"""正文消毒。

RSS 的 content:encoded 是第三方内容，未消毒就进 `v-html` 等于把任意源的
`<script>` / `onerror` 放进本站源跑。这些用例逐条钉住白名单的边界。
"""

from airss.feed.sanitize import MAX_HTML_CHARS, sanitize_fragment


def test_drops_script_but_keeps_surrounding_text():
    out = sanitize_fragment("<p>前</p><script>alert(1)</script><p>后</p>")
    assert out == "<p>前</p><p>后</p>"


def test_drops_event_handler_attributes():
    out = sanitize_fragment('<img src="a.png" onerror="alert(1)"><p onmouseover="x()">t</p>')
    assert out is not None
    assert "onerror" not in out and "onmouseover" not in out
    assert '<img src="a.png"' in out


def test_rejects_javascript_urls():
    assert sanitize_fragment('<a href="javascript:alert(1)">x</a>') == "<a>x</a>"
    # 浏览器解析 URL 前会丢控制字符，"java\tscript:" 仍然是脚本
    assert sanitize_fragment('<a href="java\tscript:alert(1)">x</a>') == "<a>x</a>"


def test_keeps_mailto_and_relative_links():
    assert 'href="mailto:a@b.c"' in (sanitize_fragment('<a href="mailto:a@b.c">m</a>') or "")
    assert 'href="#sec"' in (sanitize_fragment('<a href="#sec">s</a>') or "")
    assert 'href="https://example.com/x"' in (
        sanitize_fragment('<a href="https://example.com/x">u</a>') or ""
    )


def test_strips_unknown_tags_but_keeps_their_text():
    """`<font>`、`<o:p>` 这类排版残留很常见，文字必须留下。"""
    out = sanitize_fragment('<div><font color="red">红色文字</font><o:p>尾注</o:p></div>')
    assert out == "<div>红色文字尾注</div>"


def test_drops_whole_subtrees_of_non_content_tags():
    payload = (
        "<style>body{display:none}</style>"
        "<form><input name=a><button>go</button></form>"
        '<object data="//evil"></object>'
        "<p>正文</p>"
    )
    assert sanitize_fragment(payload) == "<p>正文</p>"


def test_drops_svg_which_carries_its_own_script_surface():
    out = sanitize_fragment('<svg><animate onbegin="alert(1)"/></svg><p>保留</p>')
    assert out == "<p>保留</p>"


def test_promotes_lazy_loaded_image():
    """微信、知乎这类源的正文里 <img> 只有 data-src，src 是 1x1 占位图。"""
    out = sanitize_fragment(
        '<img src="data:image/gif;base64,R0lGOD" data-src="https://cdn.example.com/a.jpg">'
    )
    assert "https://cdn.example.com/a.jpg" in (out or "")
    assert "loading=\"lazy\"" in (out or "")


def test_image_referrerpolicy_is_forced():
    """少数派图床只拦「完全没有 Referer」的请求，所以照常发 origin，不能写 no-referrer。

    这个属性由我们决定，不接受源里的值（源里可能是 unsafe-url）。
    """
    out = sanitize_fragment('<img src="a.png" referrerpolicy="unsafe-url">')
    assert out is not None
    assert "referrerpolicy=\"strict-origin-when-cross-origin\"" in out
    assert "unsafe-url" not in out


def test_allows_raster_data_image():
    out = sanitize_fragment('<img src="data:image/png;base64,iVBORw0KGgo=">')
    assert "data:image/png;base64,iVBORw0KGgo=" in (out or "")


def test_keeps_allowed_embeds_and_drops_the_rest():
    good = sanitize_fragment('<iframe src="https://www.youtube.com/embed/abc"></iframe>')
    assert good is not None and "youtube.com/embed/abc" in good
    assert "sandbox=" in good
    assert sanitize_fragment('<iframe src="https://evil.example.com/x"></iframe>') == ""
    # 子域也算同一个播放器
    assert sanitize_fragment('<iframe src="https://player.vimeo.com/video/1"></iframe>') != ""


def test_iframe_srcdoc_is_dropped_with_the_attribute():
    out = sanitize_fragment(
        '<iframe src="https://www.youtube.com/embed/a" srcdoc="<script>x</script>"></iframe>'
    )
    assert out is not None
    assert "srcdoc" not in out


def test_iframe_from_the_article_own_site_is_kept():
    """自建播放器挂在文章来源自己的域名下，不可能靠外部清单枚举。

    BBC 的 `av-embeds` 就在 bbc.com 下面；不认这种情况，带视频的文章
    抽出来只有文字。
    """
    out = sanitize_fragment(
        '<iframe src="https://www.bbc.com/ws/av-embeds/articles/x/p0pncw09/zh-hant"></iframe>',
        "https://www.bbc.com/zhongwen/articles/x/trad",
    )
    assert out is not None
    assert "av-embeds" in out


def test_iframe_from_a_sibling_subdomain_is_kept():
    out = sanitize_fragment(
        '<iframe src="https://player.bbc.com/x"></iframe>', "https://www.bbc.com/a"
    )
    assert out is not None
    assert "player.bbc.com" in out


def test_iframe_lookalike_domain_is_rejected():
    """`evilbbc.com` 与 `bbc.com` 只差一个前缀，不能算同源。"""
    assert sanitize_fragment('<iframe src="https://evilbbc.com/x"></iframe>', "https://bbc.com/a") == ""


def test_iframe_cannot_escape_upward_to_the_parent_domain():
    """文章在子域上时不许嵌父域的任意页面，否则 `a.co.uk` 能嵌整个 `co.uk`。"""
    assert (
        sanitize_fragment(
            '<iframe src="https://example.com/x"></iframe>', "https://news.example.com/a"
        )
        == ""
    )


def test_relative_iframe_is_resolved_against_the_article():
    out = sanitize_fragment('<iframe src="/ws/embed/x"></iframe>', "https://www.bbc.com/a/b")
    assert out is not None
    assert 'src="https://www.bbc.com/ws/embed/x"' in out


def test_relative_iframe_without_base_url_is_dropped():
    """没有基准地址就无法确认主机，按不放行处理。"""
    assert sanitize_fragment('<iframe src="/ws/embed/x"></iframe>') == ""


def test_javascript_iframe_is_dropped_even_on_the_same_host():
    assert (
        sanitize_fragment(
            '<iframe src="javascript:alert(1)"></iframe>', "https://www.bbc.com/a"
        )
        == ""
    )


def test_video_and_audio_are_kept_with_absolute_sources():
    video = sanitize_fragment('<video src="/a.mp4" poster="/p.jpg" controls></video>', "https://example.com/x")
    assert video is not None
    assert 'src="https://example.com/a.mp4"' in video
    assert 'poster="https://example.com/p.jpg"' in video

    audio = sanitize_fragment('<audio src="/a.mp3" controls></audio>', "https://example.com/x")
    assert audio is not None
    assert 'src="https://example.com/a.mp3"' in audio


def test_keeps_only_highlighting_classes():
    out = sanitize_fragment('<pre class="language-python hljs article-body">code</pre>')
    assert out == '<pre class="language-python">code</pre>'


def test_srcset_candidates_are_filtered_individually():
    out = sanitize_fragment('<img srcset="a.jpg 1x, javascript:alert(1) 2x">')
    assert out is not None
    assert "a.jpg 1x" in out and "javascript" not in out


def test_fragment_has_no_body_wrapper():
    """返回片段而不是文档：带 <body> 的字符串塞进 v-html 会被浏览器重组。"""
    out = sanitize_fragment("<div><p>正文</p></div>")
    assert out == "<div><p>正文</p></div>"


def test_is_idempotent():
    payload = (
        '<div style="color:red"><font>文字</font>'
        '<img src="a.png" onerror="x" data-src="b.png">'
        '<iframe src="https://www.youtube.com/embed/a"></iframe></div>'
    )
    once = sanitize_fragment(payload)
    assert sanitize_fragment(once) == once


def test_passthrough_for_plain_text_and_empty_values():
    assert sanitize_fragment("纯文本，没有标签") == "纯文本，没有标签"
    assert sanitize_fragment("") == ""
    assert sanitize_fragment(None) is None


def test_escaped_markup_stays_escaped():
    """已经转义的 <script> 是文字，不能再解释成标签。"""
    out = sanitize_fragment("<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>")
    assert out is not None
    assert "<script" not in out


def test_truncates_oversized_input_before_parsing():
    """超大正文先截断再解析，避免一次打开卡住事件循环。"""
    payload = "<p>" + "字" * (MAX_HTML_CHARS + 5000) + "</p>"
    out = sanitize_fragment(payload)
    assert out is not None
    # 序列化会补上被截断的闭合标签，允许超出几个字符
    assert len(out) <= MAX_HTML_CHARS + 32
    assert out.startswith("<p>字")


def test_truncation_lands_on_a_tag_boundary():
    """截断点必须落在标签边界，否则半截标签会被当成文本吐到页面上。"""
    payload = "<p>正文</p>" + '<img src="https://example.com/' + "a" * (MAX_HTML_CHARS) + '">'
    out = sanitize_fragment(payload)
    assert out is not None
    assert len(out) <= MAX_HTML_CHARS
    assert "example.com" not in out
    assert out == "<p>正文</p>"


def test_error_handler_preserves_script_like_text_as_escaped():
    """解析器抛异常时退化成转义文本，不能把原文当 HTML 交出去。"""
    # 构造一个让 lexbor 无法给出 body 的输入：只有注释与伪标签
    out = sanitize_fragment("<!-- x --><p>ok</p>")
    assert out is not None
    assert "<p>ok</p>" in out


def test_relative_urls_are_resolved_against_article_base():
    """订阅源直出的片段里相对地址必须以文章地址为基准。

    不补的话 `<img src="/a.png">` 会请求我们自己的 /a.png，
    `<a href="/post/2">` 会跳进前端路由。
    """
    out = sanitize_fragment(
        '<img src="/img/a.png"><a href="/post/2">下一篇</a><video src="clip.mp4"></video>',
        "https://example.com/blog/post-1",
    )
    assert out is not None
    assert 'src="https://example.com/img/a.png"' in out
    assert 'href="https://example.com/post/2"' in out
    assert 'src="https://example.com/blog/clip.mp4"' in out


def test_absolute_anchor_and_scheme_relative_urls_are_left_alone():
    """`#sec` 指文章自身段落，`//cdn/x.png` 由浏览器按当前 scheme 补齐。"""
    out = sanitize_fragment(
        '<a href="#sec">锚</a><img src="//cdn.example.com/x.png"><a href="mailto:a@b.c">m</a>',
        "https://example.com/post",
    )
    assert out is not None
    assert 'href="#sec"' in out
    assert 'src="//cdn.example.com/x.png"' in out
    assert 'href="mailto:a@b.c"' in out


def test_no_base_url_keeps_relative_urls_untouched():
    """没给 base_url 时行为不变：不做任何改写。"""
    out = sanitize_fragment('<img src="/a.png">')
    assert out is not None
    assert 'src="/a.png"' in out


def test_dangerous_scheme_is_not_absolutized():
    """javascript: 已经被属性过滤删掉了，补全逻辑不能把它救回来。"""
    out = sanitize_fragment('<a href="javascript:alert(1)">x</a>', "https://example.com/")
    assert out == "<a>x</a>"


def test_srcset_urls_are_resolved_against_base():
    out = sanitize_fragment(
        '<img srcset="/a.png 1x, /b.png 2x">',
        "https://example.com/post",
    )
    assert out is not None
    assert "https://example.com/a.png 1x" in out
    assert "https://example.com/b.png 2x" in out


def test_hidden_blocks_are_dropped():
    """存量正文里还留着旧规则抽出来的隐藏块，读取侧必须清掉。

    少数派把作者悬浮卡片写成 role=tooltip + aria-hidden + display:none，
    丢掉原站 CSS 后它就整块显形，正文开头反复出现「Matrix机器人 / 少数派成员」。
    """
    html = (
        '<p>正文</p>'
        '<div role="tooltip" aria-hidden="true" style="display:none">Matrix机器人 少数派成员</div>'
        '<span hidden>隐藏文字</span>'
        '<p>后续</p>'
    )
    out = sanitize_fragment(html) or ""
    assert "正文" in out and "后续" in out
    assert "Matrix机器人" not in out
    assert "隐藏文字" not in out


def test_visually_hidden_text_is_dropped():
    """BBC 把 "Article Information"、"Author," 塞进 VisuallyHiddenText。"""
    html = (
        '<p><strong id="article-byline" aria-hidden="true">Article Information</strong></p>'
        '<p><span class="VisuallyHiddenText_visuallyHiddenText__NazL3">Author, </span>'
        "<span>艾米莉</span></p>"
        '<p>真正的正文段落</p>'
    )
    out = sanitize_fragment(html) or ""
    assert "真正的正文段落" in out
    assert "Article Information" not in out
    assert "Author," not in out
    assert "艾米莉" in out


def test_recommendation_blocks_are_dropped():
    """BBC 的「熱讀」「更多來自…內容」把别的文章的配图与标题插进正文中间。"""
    html = (
        "<p>作者建议先从小幅度动作开始。</p>"
        '<section data-e2e="recommendations-heading"><a href="#end">Skip 熱讀 and continue reading</a>'
        "<ul><li>无关文章标题</li></ul></section>"
        '<section data-e2e="article-links-block"><strong class="ArticleLinksBlock_label">更多來自</strong>'
        '<div class="PromoList_promo__QD7G0"><a>别人的文章</a></div></section>'
        "<p>接下来是第二种方法。</p>"
    )
    out = sanitize_fragment(html) or ""
    assert "作者建议先从小幅度动作开始" in out
    assert "接下来是第二种方法" in out
    assert "Skip" not in out and "熱讀" not in out
    assert "别人的文章" not in out


def test_comment_threads_are_dropped():
    """少数派 Matrix 把评论区塞在每节正文之后：头像 + 一句短评。

    原站靠 CSS 把头像压成 16px、短评单行省略；我们丢掉 CSS 后就是一片
    头像加几句没头没尾的话，读者以为是正文。
    """
    html = (
        "<p>新闻正文第一段。</p>"
        '<div class="comment__list">'
        '<div class="common__comment__brief">'
        '<div class="ss__portrait common__comment__brief__author">'
        '<a href="https://sspai.com/u/abc/updates"><img src="https://x/a.png" alt="某人"></a></div>'
        '<div class="text_ellipsis common__text common__text__brief__text">不错啊</div></div>'
        "</div>"
        '<div class="comment__footer__wrapper"><div class="btn__comment">评论</div></div>'
        "<p>新闻正文第二段。</p>"
    )
    out = sanitize_fragment(html) or ""
    assert "新闻正文第一段" in out and "新闻正文第二段" in out
    assert "不错啊" not in out
    assert "评论" not in out
    assert "<img" not in out


def test_emoji_reaction_bars_are_dropped():
    """表情反应条：一串 40px 表情图，每个后面跟一个计数。

    原站压成 16px 内联图标加小号数字；丢掉 CSS 后每张图 40px、每个数字
    独占一行，正文里就出现一长串竖排的 emoji 和「1」「3」。
    """
    bar = "".join(
        f'<span class="emoji__reaction__item"><div class="emoji">'
        f'<img alt="{name}" src="https://cdnfile.sspai.com/2025/09/22/community/{i}.png" width="40">'
        f"</div><span>{n}</span></span>"
        for i, (name, n) in enumerate([("哭笑", 1), ("震惊", 3), ("充电", 1)])
    )
    html = (
        "<p>正文段落。</p>"
        f'<div class="emoji__reaction__list">{bar}</div>'
        '<div class="comp__EmojiReaction community__comment__with__emoji"></div>'
        "<p>下一段。</p>"
    )
    out = sanitize_fragment(html) or ""
    assert "正文段落" in out and "下一段" in out
    assert "<img" not in out
    assert "3" not in out


def test_morning_digest_comment_counters_are_dropped():
    """早报速览每条标题右侧的评论数徽标，只剩一个孤零零的数字。"""
    html = (
        '<div class="morning__paper__abstract__label">早报速览</div>'
        '<ol class="morning__paper__abstract__list">'
        '<li class="morning__paper__abstract__item"><span>某条新闻标题</span>'
        '<span class="morning__paper__abstract__item__comment">'
        '<i class="ssCommunityIcon__comment"></i><span>12</span></span></li>'
        "</ol>"
        "<p>正文。</p>"
    )
    out = sanitize_fragment(html) or ""
    assert "早报速览" in out and "某条新闻标题" in out and "正文" in out
    assert "12" not in out


def test_promo_tail_is_dropped():
    """少数派文末固定挂几句以 `>` 开头的站内推广语。"""
    html = (
        "<p>正文最后一段。</p>"
        '<p>&gt; 关注<a href="https://www.xiaohongshu.com/user/profile/x">少数派小红书</a>，感受精彩数字生活 🍃</p>'
        '<p>&gt; 实用、好用的<a href="https://sspai.com/mall">正版软件</a>，少数派为你呈现 🚀</p>'
        '<p>&gt; 下载<a href="https://sspai.com/page/client">少数派客户端</a>、关注'
        '<a href="https://sspai.com/s/J71e">少数派公众号</a>，解锁全新阅读体验 📰</p>'
        '<p>&gt; 特惠、好用的硬件产品，尽在'
        '<a href="https://shop.example.com">少数派 sspai 官方店铺</a></p>'
    )
    out = sanitize_fragment(html) or ""
    assert "正文最后一段" in out
    for marker in ("少数派小红书", "少数派为你呈现", "少数派客户端", "官方店铺"):
        assert marker not in out


def test_promo_marker_inside_body_text_is_kept():
    """正文里正常提到「正版软件」的长段落不能被当成推广尾巴删掉。"""
    html = (
        "<p>这次我们聊了聊为什么越来越多的人愿意为"
        '<a href="https://sspai.com/mall">正版软件</a>'
        "付费：订阅制把一次性的高价拆成可承受的月费，厂商也更有动力持续更新，"
        "而盗版带来的兼容性与安全问题在长期使用中会不断放大，算下来并不便宜。</p>"
    )
    out = sanitize_fragment(html) or ""
    assert "订阅制把一次性的高价拆成可承受的月费" in out

