import httpx
import pytest

from airss.feed.content import extract, fetch_full_content, get_content
from tests.test_ssrf import fake_resolver

RESOLVER = fake_resolver({"example.com": ["93.184.216.34"]})

PAGE = """<!doctype html>
<html><head><title>文章</title><style>body{color:red}</style></head>
<body>
<nav><a href="/">首页</a></nav>
<article>
  <h1>标题</h1>
  <p>""" + "正文内容。" * 60 + """</p>
  <p>第二段。</p>
  <img data-src="/images/a.png" src="/images/placeholder.gif">
  <a href="/next">下一篇</a>
</article>
<footer>版权所有</footer>
</body></html>"""

NO_CONTENT_PAGE = "<html><body><nav>首页</nav></body></html>"


def test_extract_finds_article_and_strips_noise():
    result = extract(PAGE, base_url="https://example.com/post")
    assert result is not None
    assert "正文内容" in result.text
    assert "版权所有" not in result.text
    assert "首页" not in result.text


def test_extract_absolutizes_image_and_link():
    result = extract(PAGE, base_url="https://example.com/post")
    assert result is not None
    assert "https://example.com/images/a.png" in result.html
    assert "https://example.com/next" in result.html


def test_extract_prefers_lazy_src():
    result = extract(PAGE, base_url="https://example.com/post")
    assert result is not None
    assert "placeholder.gif" not in result.html


def test_extract_returns_none_for_empty_page():
    assert extract(NO_CONTENT_PAGE) is None


def test_extract_falls_back_to_paragraph_density():
    html = "<html><body><div><p>" + "甲" * 150 + "</p><p>" + "乙" * 150 + "</p></div></body></html>"
    result = extract(html)
    assert result is not None
    assert "甲" in result.text and "乙" in result.text


# ---- 内嵌媒体 ----


def test_extract_keeps_a_plain_iframe_in_the_body():
    """正文里的 iframe 不该被当噪音删掉——它可能就是播放器本身。"""
    html = (
        "<html><body><article><p>"
        + "正文内容。" * 60
        + '</p><iframe src="https://www.youtube.com/embed/abc"></iframe></article></body></html>'
    )
    result = extract(html)
    assert result is not None
    assert "youtube.com/embed/abc" in result.html


def test_extract_restores_js_player_from_json_ld():
    """JS 挂载的播放器：静态 HTML 只有空壳，地址在 JSON-LD 里。

    BBC 就是这个结构，早先抽完只剩一段文字，读者看不到视频。
    """
    ld = (
        '<script type="application/ld+json">'
        '{"@context":"http://schema.org","@type":"VideoObject",'
        '"name":"标题","embedUrl":"https://www.bbc.com/ws/av-embeds/articles/x/p0pncw09/zh-hant"}'
        "</script>"
    )
    html = (
        "<html><head>"
        + ld
        + "</head><body><article><p>"
        + "正文内容。" * 60
        + '</p><figure><div data-simorgh-media-loader="inactive">'
        '<div data-e2e="media-player" class="media-player">'
        "<noscript>你的浏览器不支持播放</noscript></div></div>"
        "<figcaption>视频说明</figcaption></figure></article></body></html>"
    )
    result = extract(html, base_url="https://www.bbc.com/zhongwen/articles/x/trad")
    assert result is not None
    assert "<iframe" in result.html
    assert "av-embeds/articles/x/p0pncw09" in result.html
    # 空壳里的 noscript 提示不该还留着，否则页面上会同时出现播放器和"不支持播放"
    assert "你的浏览器不支持播放" not in result.html


def test_extract_does_not_duplicate_existing_player():
    """已经有 <video> 时不再插 iframe，否则同一段内容出现两次。"""
    ld = (
        '<script type="application/ld+json">'
        '{"@type":"VideoObject","embedUrl":"https://www.bbc.com/embed/x"}'
        "</script>"
    )
    html = (
        "<html><head>"
        + ld
        + "</head><body><article><p>"
        + "正文内容。" * 60
        + '</p><figure><div data-e2e="media-player" class="media-player">'
        '<video src="/clip.mp4" controls></video></div></figure></article></body></html>'
    )
    result = extract(html, base_url="https://www.bbc.com/a")
    assert result is not None
    assert result.html.count("<iframe") == 0
    assert result.html.count("<video") == 1


def test_extract_ignores_json_ld_without_a_media_type():
    """普通 Article 的 JSON-LD 不该触发替换。"""
    ld = '<script type="application/ld+json">{"@type":"NewsArticle","headline":"标题"}</script>'
    html = (
        "<html><head>"
        + ld
        + "</head><body><article><p>"
        + "正文内容。" * 60
        + '</p><div data-e2e="media-player" class="media-player"></div></article></body></html>'
    )
    result = extract(html, base_url="https://example.com/a")
    assert result is not None
    assert "<iframe" not in result.html


def test_extract_handles_json_ld_graph_and_list():
    """JSON-LD 有三种常见结构：单对象、数组、`@graph`。三种都要能找到。"""
    for payload in (
        '{"@graph":[{"@type":"NewsArticle"},{"@type":"VideoObject","embedUrl":"https://e.com/v"}]}',
        '[{"@type":"NewsArticle"},{"@type":["VideoObject"],"embedUrl":"https://e.com/v"}]',
    ):
        ld = f'<script type="application/ld+json">{payload}</script>'
        html = (
            "<html><head>"
            + ld
            + "</head><body><article><p>"
            + "正文内容。" * 60
            + '</p><div data-e2e="media-player" class="media-player"></div></article></body></html>'
        )
        result = extract(html, base_url="https://e.com/article")
        assert result is not None, payload
        assert "https://e.com/v" in result.html, payload


def test_extract_rejects_javascript_url_from_json_ld():
    """JSON-LD 是页面自己写的，可能带伪协议。"""
    ld = '<script type="application/ld+json">{"@type":"VideoObject","embedUrl":"javascript:alert(1)"}</script>'
    html = (
        "<html><head>"
        + ld
        + "</head><body><article><p>"
        + "正文内容。" * 60
        + '</p><div data-e2e="media-player" class="media-player"></div></article></body></html>'
    )
    result = extract(html, base_url="https://e.com/a")
    assert result is not None
    assert "javascript:" not in result.html


def test_extract_handles_malformed_json_ld():
    """SEO 插件生成的坏 JSON 很常见，不该拖垮整页抽取。"""
    ld = '<script type="application/ld+json">{ broken json ,,, }</script>'
    html = (
        "<html><head>"
        + ld
        + "</head><body><article><p>" + "正文内容。" * 60 + "</p></article></body></html>"
    )
    result = extract(html)
    assert result is not None
    assert "正文内容" in result.text


async def make_article(db, clock, url="https://example.com/post") -> int:
    from airss.feed.model import RawEntry
    from airss.feed.store import create_feed, get_feed, save_entries
    from airss.feed.urls import normalize_url

    feed = await create_feed(
        db,
        url="https://example.com/feed",
        url_normalized=normalize_url("https://example.com/feed"),
        title="源",
        link=None,
        source_type="rss",
        source_config={},
        visibility="public",
        owner_id=None,
        now=clock.now(),
    )
    loaded = await get_feed(db, feed.id)
    assert loaded is not None
    result = await save_entries(
        db, loaded, [RawEntry(title="文章", url=url, guid="g1")], now=clock.now()
    )
    return result.new_article_ids[0]


async def test_fetch_full_content_saves_html_and_text(db, clock):
    article_id = await make_article(db, clock)
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=PAGE.encode(), headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(
            db, article_id, now=clock, client=client, resolver=RESOLVER
        )

    assert seen == ["https://example.com/post"]
    assert result is not None
    assert result["source"] == "fetch"
    assert "正文内容" in str(result["text"])


async def test_fetch_full_content_is_cached(db, clock):
    article_id = await make_article(db, clock)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=PAGE.encode(), headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)
        await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)

    assert calls == 1


async def test_fetch_full_content_replaces_feed_summary(db, clock):
    article_id = await make_article(db, clock)
    # 先入库一个短摘要（source='excerpt' 表示"值得补抓"）
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, '<p>短摘要…查看全文</p>', '短摘要…查看全文', 'excerpt', '2026-01-01T00:00:00.000000Z')",
        (article_id,),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=PAGE.encode(), headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)

    assert result is not None
    assert result["source"] == "fetch"
    assert "正文内容" in str(result["text"])


async def test_source_full_text_is_not_refetched(db, clock):
    """源自己给了全文（source='feed'）就不该再去原网页抓一遍。"""
    article_id = await make_article(db, clock)
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, ?, ?, 'feed', '2026-01-01T00:00:00.000000Z')",
        (article_id, "<p>" + "源站全文" * 300 + "</p>", "源站全文" * 300),
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=PAGE.encode(), headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)

    assert calls == 0
    assert result is not None and result["source"] == "feed"


async def test_fetch_full_content_force_refreshes(db, clock):
    article_id = await make_article(db, clock)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=PAGE.encode(), headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)
        # 强制抓取应触发第二次网络请求
        await fetch_full_content(db, article_id, force=True, now=clock, client=client, resolver=RESOLVER)

    assert calls == 2


async def test_fetch_failure_is_recorded_not_raised(db, clock):
    article_id = await make_article(db, clock)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)

    assert result is not None
    assert result["html"] is None
    assert result["error"] is not None


async def test_unparseable_page_records_error(db, clock):
    article_id = await make_article(db, clock)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=NO_CONTENT_PAGE.encode())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)

    assert result is not None
    assert "未能" in str(result["error"])


async def test_missing_content_returns_none(db, clock):
    assert await get_content(db, 999999) is None


async def test_list_query_does_not_touch_article_contents(db, clock):
    """spec 4.7 的核心约束：列表不能读正文表。"""
    article_id = await make_article(db, clock)
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, '<p>x</p>', 'x', 'feed', '2026-01-01T00:00:00.000000Z')",
        (article_id,),
    )

    plan = await db.fetch_all(
        "EXPLAIN QUERY PLAN SELECT id, title, url, published_at FROM articles "
        "WHERE feed_id = 1 ORDER BY published_at DESC, id DESC LIMIT 50"
    )
    detail = " ".join(str(row["detail"]) for row in plan)
    assert "article_contents" not in detail


@pytest.mark.parametrize("content_type", ["text/html; charset=utf-8", "text/html; charset=gbk"])
async def test_charset_from_content_type(db, clock, content_type: str):
    article_id = await make_article(db, clock)
    body = PAGE.encode("utf-8") if "utf-8" in content_type else PAGE.encode("gbk")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": content_type})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(db, article_id, now=clock, client=client, resolver=RESOLVER)

    assert result is not None and result["html"]


def test_extract_prioritizes_specific_wangeditor_over_article_wrapper():
    """验证优先匹配具体的正文富文本容器（如少数派 wangEditor-txt），防止通用 article 标签把作者卡片与分享组件包含进来。"""
    page = """
    <article>
        <div class="author-card">主作者：测试编辑部 关注作者 商业深度解读</div>
        <div class="wangEditor-txt">
            <p>""" + "少数派精选文章深度正文。" * 20 + """</p>
            <p>第二段核心论述。</p>
        </div>
        <div class="share-box">微信扫码分享 分享到微博 收藏本文</div>
    </article>
    """
    result = extract(page, base_url="https://sspai.com/post/118999")
    assert result is not None
    assert "少数派精选文章深度正文" in result.text
    assert "主作者" not in result.text
    assert "商业深度解读" not in result.text
    assert "微信扫码分享" not in result.text


def test_extract_adds_referrerpolicy_and_loading_to_images():
    """提取正文时为图片注入 referrerpolicy，避免第三方 CDN 防盗链拦截。

    少数派图床的拦截条件是「完全没有 Referer」：不带就 403，带任何来源都放行。
    所以策略是照常发 origin，而不是 no-referrer。
    """
    page = """
    <div class="article-content">
        <p>""" + "正文内容。" * 20 + """</p>
        <img data-original="https://cdnfile.sspai.com/2026/img.jpg" src="/placeholder.png">
    </div>
    """
    result = extract(page, base_url="https://sspai.com/post/118999")
    assert result is not None
    assert "https://cdnfile.sspai.com/2026/img.jpg" in result.html
    assert 'referrerpolicy="strict-origin-when-cross-origin"' in result.html
    assert 'loading="lazy"' in result.html


def test_extract_drops_hidden_author_card():
    """少数派的作者悬浮卡片靠 aria-hidden + display:none 藏起来。

    抽取时丢掉原站 CSS，它就会整块显形；不清掉的话正文开头会反复出现
    「Matrix机器人 / 少数派成员 / 运行在 Matrix 上的机器人」，还带好几张
    同一个头像的裂图。
    """
    body = "真正的正文第一段。" * 12
    page = (
        '<html><body><article class="normal-article">'
        '<div class="article__header">'
        '<div role="tooltip" aria-hidden="true" style="width:undefinedpx;display:none">'
        "<span>Matrix机器人</span><span>少数派成员</span><span>运行在 Matrix 上的机器人</span>"
        '<img src="https://cdnfile.sspai.com/avatar.jpg">'
        "</div></div>"
        f"<div class=\"article-body\"><p>{body}</p></div>"
        "</article></body></html>"
    )
    result = extract(page, base_url="https://sspai.com/post/119184")
    assert result is not None
    assert "真正的正文第一段" in result.text
    assert "Matrix机器人" not in result.text
    assert "少数派成员" not in result.text
    assert "avatar.jpg" not in result.html


def test_extract_drops_recommendation_block():
    """BBC 的「熱讀」把别的文章的图与标题整块插进正文，读者会以为是本文内容。"""
    body = "正文段落内容。" * 12
    page = (
        "<html><body><article>"
        f"<p>{body}</p>"
        '<section data-e2e="recommendations-heading">'
        '<a href="#end-of-recommendations">Skip 熱讀 and continue reading</a>'
        "<ul><li>中国以AI奇境接待各国领袖</li></ul></section>"
        f"<p>{body}</p>"
        "</article></body></html>"
    )
    result = extract(page, base_url="https://www.bbc.com/zhongwen/articles/x/trad")
    assert result is not None
    assert "Skip" not in result.text
    assert "中国以AI奇境接待各国领袖" not in result.text


def test_extract_falls_back_to_readability_when_selectors_fail():
    """主路径的选择器与段落密度都失效时，readability 兜底要能拿到正文。"""
    # 单个 <p> 里塞满 <br> 分段：段落密度兜底（要求 >=2 个 <p>）识别不了
    body = "第一段正文内容。第二段正文内容。第三段正文内容。" * 12
    page = (
        "<html><body><div class='weird-wrapper'><h1>标题</h1>"
        f"<p>{body.replace('。', '。<br>')}</p></div></body></html>"
    )
    result = extract(page, base_url="https://example.com/post")
    assert result is not None
    assert "第一段正文内容" in result.text


def test_readability_is_not_preferred_over_selector_path():
    """主路径能抽出来时不能被 readability 抢走——它会把模板文字带进正文。"""
    page = (
        "<html><body><article><p>" + "正确正文。" * 80 + "</p></article>"
        "<div>Follow us on Google Newsletter Subscribe now</div></body></html>"
    )
    result = extract(page)
    assert result is not None
    assert "Follow us" not in result.text


def test_decode_prefers_meta_charset_when_header_is_silent():
    """头部没写 charset、页面 <meta charset=gb2312> 声明时不能按 utf-8 硬解成乱码。"""
    from airss.feed.content import _decode

    zh = "中国经济增长放缓，专家认为这与全球需求疲软有关。" * 10
    raw = f'<html><head><meta charset="gb2312"></head><body><p>{zh}</p></body></html>'.encode(
        "gb18030"
    )
    text = _decode(raw, "text/html")
    assert "\ufffd" not in text
    assert "中国经济增长放缓" in text


def test_decode_survives_header_lying_about_utf8():
    """头部谎称 utf-8、实际是 GBK 的站点也要解对，不能整页 U+FFFD。"""
    from airss.feed.content import _decode

    zh = "这是一段中文正文，用来验证字符集嗅探。" * 20
    raw = f"<html><body><p>{zh}</p></body></html>".encode("gb18030")
    text = _decode(raw, "text/html; charset=utf-8")
    assert "\ufffd" not in text
    assert "验证字符集嗅探" in text


def test_decode_respects_bom():
    from airss.feed.content import _decode

    text = _decode("\ufeff中文正文".encode("utf-8"), "text/html; charset=gb18030")
    assert text.startswith("中文正文")


def test_decode_keeps_utf8_page_intact():
    from airss.feed.content import _decode

    body = '<html><head><meta charset="utf-8"></head><body><p>纯中文内容</p></body></html>'
    assert "纯中文内容" in _decode(body.encode("utf-8"), "text/html")


def test_extract_strips_percentage_padding_from_media_boxes():
    """图片占位盒的百分比 padding 要删掉，否则图片下方会多出一整块空白。"""
    page = (
        '<html><body><article>'
        '<figure><div style="padding-bottom:56.22%">'
        '<img src="https://example.com/a.jpg" width="1535" height="863">'
        "<p>图像来源，Getty Images</p></div></figure>"
        "<p>" + "正文内容。" * 60 + "</p>"
        "</article></body></html>"
    )
    result = extract(page, base_url="https://example.com/post")
    assert result is not None
    assert "padding-bottom" not in result.html
    assert "https://example.com/a.jpg" in result.html
    assert "图像来源" in result.text


def test_extract_keeps_other_declarations_in_stripped_style():
    """只摘掉百分比 padding，同一 style 里的其它声明要留下。"""
    page = (
        "<html><body><article>"
        '<div style="padding-bottom:60%;overflow:hidden;color:red">'
        '<img src="https://example.com/b.jpg"></div>'
        "<p>" + "正文内容。" * 60 + "</p>"
        "</article></body></html>"
    )
    result = extract(page, base_url="https://example.com/post")
    assert result is not None
    assert "padding-bottom" not in result.html
    assert "overflow:hidden" in result.html
    assert "color:red" in result.html


def test_extract_keeps_percentage_padding_on_text_blocks():
    """纯文本块的百分比 padding 是正常排版意图，不能动。"""
    page = (
        "<html><body><article>"
        '<div style="padding-bottom:20%"><p>这是一段带留白的说明文字。</p></div>'
        "<p>" + "正文内容。" * 60 + "</p>"
        "</article></body></html>"
    )
    result = extract(page, base_url="https://example.com/post")
    assert result is not None
    assert "padding-bottom:20%" in result.html


def test_strip_aspect_boxes_is_idempotent():
    """重复清洗不应该有任何变化——入库和读取两侧都会调用它。"""
    from selectolax.lexbor import LexborHTMLParser

    from airss.feed.content import _strip_aspect_boxes

    html = (
        '<div style="padding-top:150%"><img src="a.jpg"><p>图注</p></div>'
        '<div style="padding-bottom:56%;overflow:hidden"><video src="b.mp4"></video></div>'
    )
    tree = LexborHTMLParser(html)
    _strip_aspect_boxes(tree.root)
    first = tree.root.html or ""
    tree2 = LexborHTMLParser(first)
    _strip_aspect_boxes(tree2.root)
    assert (tree2.root.html or "") == first
    assert "%" not in first


def test_strip_aspect_boxes_handles_media_in_descendants():
    """媒体藏在更深的子节点里也要认出来，只要节点自己带百分比 padding。"""
    from selectolax.lexbor import LexborHTMLParser

    from airss.feed.content import _strip_aspect_boxes

    html = (
        '<div style="padding-bottom:70%"><figure><div class="inner">'
        '<img src="a.jpg"></div></figure></div>'
    )
    tree = LexborHTMLParser(html)
    _strip_aspect_boxes(tree.root)
    assert "padding-bottom" not in (tree.root.html or "")


def test_clean_stored_html_strips_legacy_aspect_boxes():
    """v9 之前入库的老正文要靠读取侧清洗，否则用户不重新提取就一直看见空白。"""
    from airss.feed.content import clean_stored_html

    stored = (
        '<figure><div style="padding-bottom:56.22%"><img src="a.jpg"></div></figure>'
        "<p>正文段落</p>"
    )
    out = clean_stored_html(stored)
    assert out is not None
    assert "padding-bottom" not in out
    assert "<img" in out
    assert "正文段落" in out


def test_clean_stored_html_keeps_fragment_shape():
    """不能用 root.html —— 那会把整段正文重新包进 <body>，前端会多出空白边距。"""
    from airss.feed.content import clean_stored_html

    out = clean_stored_html(
        '<div style="padding-top:60%"><img src="a.jpg"></div><p>正文</p>'
    )
    assert out is not None
    assert "<body" not in out
    assert out.startswith("<div")


def test_clean_stored_html_is_noop_for_plain_text():
    """没有百分比 padding 的正文要原样返回，别为每次打开都付解析成本。"""
    from airss.feed.content import clean_stored_html

    html = "<p>普通正文，没有占位盒。</p>"
    assert clean_stored_html(html) is html
    assert clean_stored_html(None) is None
    assert clean_stored_html("") == ""


async def test_get_content_cleans_legacy_aspect_boxes(db, clock):
    """库里存着的老正文带着占位盒 padding，读出来时就得是干净的。

    这条路径是唯一的读取出口（文章详情、AI 摘要、知识库导入都走它），
    所以清洗放这里，老数据不用重新提取也能立刻看到效果。
    """
    article_id = await make_article(db, clock)
    legacy = (
        '<figure><div style="padding-bottom:56.22%">'
        '<img src="https://example.com/a.jpg"></div></figure>'
        "<p>" + "正文内容。" * 60 + "</p>"
    )
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, ?, ?, 'fetch', '2026-01-01T00:00:00.000000Z')",
        (article_id, legacy, "正文内容。" * 60),
    )

    stored = await get_content(db, article_id)

    assert stored is not None
    html = str(stored["html"])
    assert "padding-bottom" not in html
    assert "<figure>" in html and "<img" in html
    assert "<body" not in html
    # text 字段不动：清洗只影响渲染，不影响检索与 AI 输入
    assert stored["text"] == "正文内容。" * 60


async def test_get_content_fills_missing_text_from_html(db, clock):
    """v9 之前入库只写 html，text 列是空的。读取时补算，AI 才有正文可用。

    补算必须走读取路径：AI 摘要、批量总结、阅读报告都只调 get_content，
    让它们为历史文章重新联网抓一遍是不可接受的。
    """
    article_id = await make_article(db, clock)
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, ?, NULL, 'feed', '2026-01-01T00:00:00.000000Z')",
        (article_id, "<p>第一段。</p><p>第二段。</p>"),
    )

    stored = await get_content(db, article_id)

    assert stored is not None
    assert stored["text"] == "第一段。\n\n第二段。"


async def test_get_content_keeps_stored_text(db, clock):
    """已经有 text 的行原样返回，不要用清洗后的 html 覆盖它。"""
    article_id = await make_article(db, clock)
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, ?, ?, 'feed', '2026-01-01T00:00:00.000000Z')",
        (article_id, "<p>清洗前</p>", "入库时的文本"),
    )

    stored = await get_content(db, article_id)

    assert stored is not None
    assert stored["text"] == "入库时的文本"


# ---- Telegram 单帖 ----

# t.me 单帖页的静态 HTML：正文由 JS 挂载，服务端只吐出这排按钮。
_TELEGRAM_SHELL = """<!doctype html>
<html><body>
<div class="tgme_page_widget_actions">
  <a class="tgme_action_button_new" href="//telegram.org/dl">Download</a>
  <a class="tgme_action_button_new" href="/context">Context</a>
  <a class="tgme_action_button_new" href="/embed">Embed</a>
  <a class="tgme_action_button_new" href="/view">View In Channel</a>
  <a class="tgme_action_button_new" href="/copy">Copy</a>
</div>
</body></html>"""

# 小部件版：图片走 background-image，正文在 .js-message_text，
# 被引用的上一条在 .tgme_widget_message_reply 里。
_TELEGRAM_WIDGET = """<!doctype html>
<html><body>
<div class="tgme_widget_message" data-post="tnews365/35777">
  <div class="tgme_widget_message_user"><a href="https://t.me/tnews365"><img src="https://cdn5.telesco.pe/avatar.jpg"></a></div>
  <div class="tgme_widget_message_bubble">
    <a class="tgme_widget_message_bubble_logo" href="//core.telegram.org/widgets"></a>
    <div class="tgme_widget_message_author"><a href="https://t.me/tnews365"><span>频道名</span></a></div>
    <a class="tgme_widget_message_reply" href="https://t.me/tnews365/35772">
      <div class="tgme_widget_message_author"><span>频道名</span></div>
      <div class="tgme_widget_message_text js-message_reply_text">这是被引用的上一条，绝不该出现在本条正文里。</div>
    </a>
    <a class="tgme_widget_message_photo_wrap" href="https://t.me/tnews365/35777"
       style="width:800px;background-image:url('https://cdn5.telesco.pe/photo.jpg')"></a>
    <div class="tgme_widget_message_text js-message_text" dir="auto">本条正文第一段。<br>第二段带一个<a href="/s/abc">站内链接</a>。</div>
    <div class="tgme_widget_message_footer js-message_footer">
      <span class="tgme_widget_message_views">36.1K</span>
      <time datetime="2026-11-12T13:57:07+00:00">Nov 12 at 13:57</time>
    </div>
  </div>
</div>
</body></html>"""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://t.me/tnews365/35794", "https://t.me/tnews365/35794?embed=1&discussion=0"),
        ("https://t.me/s/tnews365/35794", "https://t.me/tnews365/35794?embed=1&discussion=0"),
        ("http://t.me/tnews365/35794/", "https://t.me/tnews365/35794?embed=1&discussion=0"),
        # 已经是小部件地址就不要再套一层参数
        ("https://t.me/tnews365/35794?embed=1", "https://t.me/tnews365/35794?embed=1"),
        # 频道列表页本身是服务端渲染，不该被改写
        ("https://t.me/s/tnews365", None),
        ("https://example.com/post/1", None),
        ("https://t.me/tnews365", None),
    ],
)
def test_telegram_widget_url_rewrites_only_single_posts(raw, expected):
    from airss.feed.content import telegram_widget_url

    assert telegram_widget_url(raw) == expected


def test_extract_reads_telegram_widget_but_not_the_button_shell():
    """静态单帖页只剩按钮；小部件页才是正文。"""
    assert extract(_TELEGRAM_SHELL) is None

    result = extract(_TELEGRAM_WIDGET, base_url="https://t.me/tnews365/35777")
    assert result is not None
    assert "本条正文第一段" in result.text
    assert "第二段" in result.text
    # 引用上一条、频道名、浏览量都不是这条消息的内容
    assert "被引用的上一条" not in result.text
    assert "36.1K" not in result.text
    assert "频道名" not in result.text
    assert "Download" not in result.text


def test_extract_turns_telegram_background_image_into_img():
    """小部件用 background-image 铺图，没有 <img>，前端认不出来。"""
    result = extract(_TELEGRAM_WIDGET, base_url="https://t.me/tnews365/35777")
    assert result is not None
    assert "<img" in result.html
    assert "https://cdn5.telesco.pe/photo.jpg" in result.html


def test_extract_absolutizes_links_inside_telegram_text():
    result = extract(_TELEGRAM_WIDGET, base_url="https://t.me/tnews365/35777")
    assert result is not None
    assert "https://t.me/s/abc" in result.html


def test_extract_turns_telegram_br_into_paragraphs():
    """正文用 <br> 分段，前端只给 <p> 加首行缩进与段间距。"""
    result = extract(_TELEGRAM_WIDGET, base_url="https://t.me/tnews365/35777")
    assert result is not None
    paragraphs = result.html.count("<p>")
    assert paragraphs == 2
    assert "<br" not in result.html
    assert "<p>本条正文第一段。</p>" in result.html
    # 行内标记留在段落里，不能拆散
    assert "<p>第二段带一个<a" in result.html


def test_extract_keeps_telegram_blockquote_out_of_paragraphs():
    """引用块自己就是一段，再套一层 <p> 会嵌套两层段落。"""
    html = _TELEGRAM_WIDGET.replace(
        "本条正文第一段。",
        "<blockquote>被引用的一句话。</blockquote>开头的话。",
    )
    result = extract(html, base_url="https://t.me/tnews365/35777")
    assert result is not None
    assert "<blockquote>被引用的一句话。</blockquote>" in result.html
    assert "<p><blockquote>" not in result.html
    assert "<p>开头的话。" in result.html


def test_extract_does_not_emit_nested_telegram_text_twice():
    """t.me 会把正文 div 自己再套一层同名 div，两层都收就读两遍。"""
    doubled = _TELEGRAM_WIDGET.replace(
        '<div class="tgme_widget_message_text js-message_text" dir="auto">本条正文第一段。',
        '<div class="tgme_widget_message_text js-message_text" dir="auto">'
        '<div class="tgme_widget_message_text js-message_text" dir="auto">本条正文第一段。',
    ).replace(
        "第二段带一个<a href=\"/s/abc\">站内链接</a>。</div>",
        "第二段带一个<a href=\"/s/abc\">站内链接</a>。</div></div>",
    )
    result = extract(doubled, base_url="https://t.me/tnews365/35777")
    assert result is not None
    assert result.html.count("本条正文第一段") == 1
    assert result.text.count("本条正文第一段") == 1


def test_needs_full_text_does_not_refetch_for_missing_paragraphs():
    """段落缺失在读取侧就能补，不该为此联网重抓。"""
    from airss.feed.content import needs_full_text

    flat = {
        "html": "<p>第一段</p>",
        "text": "第一段 第二段",
        "source": "fetch",
    }
    assert needs_full_text(flat) is False
    excerpt = {"html": "<p>摘要</p>", "text": "摘要", "source": "excerpt"}
    assert needs_full_text(excerpt) is True
    assert needs_full_text(None) is True


def test_needs_full_text_refetches_legacy_file_card():
    """老版本存的「文件」帖只有一行文件名，补图要重抓一次。"""
    from airss.feed.content import needs_full_text

    legacy = {
        "html": (
            '<p>文件：<a href="https://t.me/clsvip/37725">公告全知道20261122.png</a>'
            "（3.5 MB）</p><p>#魅视科技</p>"
        ),
        "text": "文件：公告全知道20261122.png（3.5 MB） #魅视科技",
        "source": "fetch",
    }
    assert needs_full_text(legacy) is True


def test_needs_full_text_ignores_normal_news_mentioning_files():
    """「据港交所文件：小米回购…」不是附件卡，不该因为这两个字就重抓。"""
    from airss.feed.content import needs_full_text

    news = {
        "html": "<p>据港交所文件：小米集团于11月24日耗资4990万港元回购190万股B类股份。</p>",
        "text": "据港交所文件：小米集团于11月24日耗资4990万港元回购190万股B类股份。",
        "source": "fetch",
    }
    assert needs_full_text(news) is False


def test_needs_full_text_stops_after_file_card_gains_image():
    """补过图或已退化成附件卡片的，不再重复重抓。"""
    from airss.feed.content import needs_full_text

    with_image = {
        "html": (
            '<figure><img src="https://cdn1.telesco.pe/file/x.jpg" alt="">'
            '<figcaption>文件：公告全知道20261122.png（3.5 MB）</figcaption></figure>'
        ),
        "text": "文件：公告全知道20261122.png（3.5 MB）",
        "source": "fetch",
    }
    assert needs_full_text(with_image) is False

    card_only = {
        "html": (
            '<figure><figcaption>文件：<a href="https://t.me/clsvip/37725">'
            "公告全知道20261122.png</a>（3.5 MB）· 点文件名可去原帖查看</figcaption></figure>"
        ),
        "text": "文件：公告全知道20261122.png（3.5 MB）",
        "source": "fetch",
    }
    assert needs_full_text(card_only) is False


def test_is_telegram_menu_text_spots_legacy_junk():
    """老版本把按钮排当成正文存了下来，这些条目必须重抓。"""
    from airss.feed.content import is_telegram_menu_text

    legacy = (
        'Download Context Embed View In Channel <script async '
        'src="https://telegram.org/js/telegram-widget.js?24"></script> Copy'
    )
    assert is_telegram_menu_text(legacy) is True
    assert is_telegram_menu_text("乌克兰已在4天内连续3次袭击克里米亚大桥。") is False
    assert is_telegram_menu_text(None) is False


async def test_stored_telegram_menu_is_refetched(db, clock):
    """存成按钮排的老条目要能自动自救，而不是永远显示空白。"""
    article_id = await make_article(db, clock, url="https://t.me/tnews365/35777")
    await db.execute(
        "INSERT INTO article_contents (article_id, html, text, source, fetched_at) "
        "VALUES (?, ?, ?, 'fetch', '2026-01-01T00:00:00.000000Z')",
        (
            article_id,
            "<div>Download Context Embed View In Channel Copy</div>",
            "Download Context Embed View In Channel Copy",
        ),
    )

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200, content=_TELEGRAM_WIDGET.encode(), headers={"content-type": "text/html"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(db, article_id, now=clock, client=client)

    # 抓的是小部件地址，不是文章里那个 JS 空壳
    assert seen == ["https://t.me/tnews365/35777?embed=1&discussion=0"]
    assert result is not None
    assert "本条正文第一段" in str(result["text"])


# 视频帖：mp4 地址带几小时就过期的 token，写进正文明天就打不开；
# 封面图地址固定，留着当海报，播放交给原帖。
_TELEGRAM_VIDEO = """<!doctype html>
<html><body>
<div class="tgme_widget_message" data-post="durov/546">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_author"><span>频道名</span></div>
    <a class="tgme_widget_message_video_player js-message_video_player" href="https://t.me/durov/546">
      <i class="tgme_widget_message_video_thumb"
         style="background-image:url('https://cdn4.telesco.pe/thumb.jpg')"></i>
      <div class="tgme_widget_message_video_wrap">
        <video src="https://cdn4.telesco.pe/file/clip.mp4?token=SHORTLIVED" class="tgme_widget_message_video"></video>
      </div>
      <time class="message_video_duration js-message_video_duration">0:37</time>
    </a>
    <div class="tgme_widget_message_text js-message_text">视频配的说明文字。</div>
  </div>
</div>
</body></html>"""

# 文件/语音卡片：只有标题，真正的下载地址同样会过期。
_TELEGRAM_DOCUMENT = """<!doctype html>
<html><body>
<div class="tgme_widget_message" data-post="meduzalive/150821">
  <div class="tgme_widget_message_bubble">
    <a class="tgme_widget_message_document_wrap" href="https://t.me/meduzalive/150821">
      <div class="tgme_widget_message_document_icon accent_bg audio"></div>
      <div class="tgme_widget_message_document">
        <div class="tgme_widget_message_document_title">Требования Путина</div>
        <div class="tgme_widget_message_document_extra">Радио Медуза</div>
      </div>
    </a>
    <div class="tgme_widget_message_text js-message_text">节目简介一段。</div>
  </div>
</div>
</body></html>"""

# 文件型附件（图片以「文件」形式发出）。og:image 是附件缩略图，值得去取。
_TELEGRAM_FILE_DOCUMENT = """<!doctype html>
<html><body>
<div class="tgme_widget_message" data-post="clsvip/37772">
  <div class="tgme_widget_message_bubble">
    <a class="tgme_widget_message_document_wrap" href="https://t.me/clsvip/37772">
      <div class="tgme_widget_message_document_icon accent_bg"></div>
      <div class="tgme_widget_message_document">
        <div class="tgme_widget_message_document_title">机构调研20261124-1.png</div>
        <div class="tgme_widget_message_document_extra">268.1 KB</div>
      </div>
    </a>
    <div class="tgme_widget_message_text js-message_text">【机构调研】这家半导体材料供应商化学机械抛光液全球市场占有率逐年提升。</div>
  </div>
</div>
</body></html>"""

# 相册帖：十张图夹在文字中间，统一提到开头会读成两组不相干的内容。
_TELEGRAM_ALBUM = """<!doctype html>
<html><body>
<div class="tgme_widget_message" data-post="durov/300">
  <div class="tgme_widget_message_bubble">
    <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn4.telesco.pe/a.jpg')"></a>
    <div class="tgme_widget_message_text js-message_text">第一段文字。</div>
    <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn4.telesco.pe/b.jpg')"></a>
    <div class="tgme_widget_message_text js-message_text">第二段文字。</div>
  </div>
</div>
</body></html>"""


def test_extract_telegram_video_keeps_poster_and_drops_expiring_src():
    result = extract(_TELEGRAM_VIDEO, base_url="https://t.me/durov/546")
    assert result is not None
    # 过期签名地址绝对不能进正文
    assert "token=SHORTLIVED" not in result.html
    assert ".mp4" not in result.html
    # 固定地址的封面留着，并且能点回原帖
    assert "https://cdn4.telesco.pe/thumb.jpg" in result.html
    assert 'href="https://t.me/durov/546"' in result.html
    assert "视频" in result.text
    # 说明文字还在
    assert "视频配的说明文字" in result.text


def test_extract_telegram_document_keeps_title_as_link():
    result = extract(_TELEGRAM_DOCUMENT, base_url="https://t.me/meduzalive/150821")
    assert result is not None
    assert "Требования Путина" in result.text
    # 音频卡片要标出来，否则读者以为这是正文里的一句话
    assert "音频" in result.text
    assert 'href="https://t.me/meduzalive/150821"' in result.html


def test_extract_telegram_document_shows_preview_when_available():
    """文件型附件的缩略图来自帖子页 og:image，拿到就该按图片渲染。"""
    result = extract(
        _TELEGRAM_FILE_DOCUMENT,
        base_url="https://t.me/clsvip/37772",
        telegram_preview="https://cdn1.telesco.pe/file/thumb.jpg",
    )
    assert result is not None
    assert 'src="https://cdn1.telesco.pe/file/thumb.jpg"' in result.html
    # 附件名要留着，读者才知道这是哪份文件
    assert "机构调研20261124-1.png" in result.text
    assert result.preview_url is None


def test_extract_telegram_document_asks_for_post_page_without_preview():
    """没有缩略图时把帖子页地址交回给调用方，好让它再抓一次。"""
    result = extract(_TELEGRAM_FILE_DOCUMENT, base_url="https://t.me/clsvip/37772")
    assert result is not None
    assert result.preview_url == "https://t.me/clsvip/37772"
    # 不能为了凑版面塞一个没有地址的 <img>，那只会变成破图
    assert "<img" not in result.html
    # 「网页端不提供预览」是错的：og:image 里其实有，只是这次没去取
    assert "不提供预览" not in result.html


def test_extract_telegram_audio_document_does_not_ask_for_preview():
    """音频的 og:image 是频道头像，拿来当预览会往正文里插一张头像。"""
    result = extract(_TELEGRAM_DOCUMENT, base_url="https://t.me/meduzalive/150821")
    assert result is not None
    assert result.preview_url is None
    assert "音频" in result.text


def test_extract_telegram_document_falls_back_to_caption_without_post():
    """帖子页地址都没有时，只能给一行说明，且不能承诺做不到的事。"""
    bare = _TELEGRAM_FILE_DOCUMENT.replace(' data-post="clsvip/37772"', "")
    result = extract(bare, base_url=None)
    assert result is not None
    assert result.preview_url is None
    assert "机构调研20261124-1.png" in result.html
    assert "去原帖查看" not in result.html


def test_extract_telegram_keeps_media_in_document_order():
    """相册帖的图片与文字必须按原顺序排，不能把图都提到开头。"""
    result = extract(_TELEGRAM_ALBUM, base_url="https://t.me/durov/300")
    assert result is not None
    order = [
        result.html.find("a.jpg"),
        result.html.find("第一段文字"),
        result.html.find("b.jpg"),
        result.html.find("第二段文字"),
    ]
    assert -1 not in order
    assert order == sorted(order)


def test_extract_telegram_photo_is_not_wrapped_in_link():
    """正文图片外面不能包 <a>：点了会跳外站，而这该打开灯箱。"""
    result = extract(_TELEGRAM_ALBUM, base_url="https://t.me/durov/300")
    assert result is not None
    assert "<figure><img" in result.html
    assert "<figure><a" not in result.html


def test_extract_telegram_media_only_post_is_not_rejected():
    """只发一段视频、没有文字的帖子不该因为凑不够字数被判抽取失败。"""
    bare = _TELEGRAM_VIDEO.replace(
        '<div class="tgme_widget_message_text js-message_text">视频配的说明文字。</div>', ""
    )
    result = extract(bare, base_url="https://t.me/durov/546")
    assert result is not None
    assert "https://cdn4.telesco.pe/thumb.jpg" in result.html


# 帖子页：没有正文，只有 og:meta。实抓过 clsvip/37772，结构就是这样。
_TELEGRAM_POST_PAGE = """<!doctype html>
<html><head>
<meta property="og:title" content="频道名">
<meta property="og:image" content="https://cdn1.telesco.pe/file/thumb-abc.jpg">
<meta property="og:description" content="文件说明">
</head><body><script>location.hash=''</script></body></html>"""


async def test_fetch_full_content_takes_thumbnail_from_post_page(db, clock):
    """文档型帖要抓两跳：小部件页拿正文，帖子页拿附件缩略图。"""
    article_id = await make_article(db, clock, url="https://t.me/clsvip/37772")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        body = _TELEGRAM_POST_PAGE if "embed=" not in str(request.url) else _TELEGRAM_FILE_DOCUMENT
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/html"})

    resolver = fake_resolver({"t.me": ["149.154.167.99"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(
            db, article_id, now=clock, client=client, resolver=resolver
        )

    # 先小部件页、后帖子页，顺序固定
    assert len(seen) == 2
    assert "embed=1" in seen[0]
    assert "embed=" not in seen[1]
    assert result is not None
    html = str(result["html"])
    assert 'src="https://cdn1.telesco.pe/file/thumb-abc.jpg"' in html
    # 附件名与大小仍然在正文里，读者知道这是哪份文件
    assert "机构调研20261124-1.png" in str(result["text"])


async def test_fetch_full_content_keeps_text_when_post_page_fails(db, clock):
    """帖子页打不开时正文不能丢，只是退成一行附件说明。"""
    article_id = await make_article(db, clock, url="https://t.me/clsvip/37772")

    def handler(request: httpx.Request) -> httpx.Response:
        if "embed=" in str(request.url):
            return httpx.Response(
                200,
                content=_TELEGRAM_FILE_DOCUMENT.encode(),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(500, content=b"boom")

    resolver = fake_resolver({"t.me": ["149.154.167.99"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_full_content(
            db, article_id, now=clock, client=client, resolver=resolver
        )

    assert result is not None
    assert result["source"] == "fetch"
    assert result["error"] is None
    html = str(result["html"])
    assert "<img" not in html
    assert "机构调研20261124-1.png" in html


async def test_fetch_full_content_skips_post_page_for_audio(db, clock):
    """音频附件的 og:image 是频道头像，不该为它多抓一次帖子页。"""
    article_id = await make_article(db, clock, url="https://t.me/meduzalive/150821")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200, content=_TELEGRAM_DOCUMENT.encode(), headers={"content-type": "text/html"}
        )

    resolver = fake_resolver({"t.me": ["149.154.167.99"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await fetch_full_content(db, article_id, now=clock, client=client, resolver=resolver)

    assert len(seen) == 1


async def test_fetch_full_content_skips_post_page_for_plain_posts(db, clock):
    """普通 Telegram 相册帖没有文档块，不该多抓一次帖子页。"""
    article_id = await make_article(db, clock, url="https://t.me/durov/300")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200, content=_TELEGRAM_ALBUM.encode(), headers={"content-type": "text/html"}
        )

    resolver = fake_resolver({"t.me": ["149.154.167.99"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await fetch_full_content(db, article_id, now=clock, client=client, resolver=resolver)

    assert len(seen) == 1

