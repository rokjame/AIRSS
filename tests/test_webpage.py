"""原网页模式的消毒与改写。

重点不是"能不能显示"，而是"删干净没有"：这个端点把第三方 HTML 从我们的
域名下发，漏掉一个 `<script>` 或一个 `onerror=`，站点就能用读者的登录态
调 `/api/...`。所以每条断言都盯着"某类可执行内容不在了"。
"""

from __future__ import annotations

from airss.feed.webpage import (
    _rewrite_css_urls,
    rewrite_page,
    sniff_resource_type,
)

PAGE = """<!doctype html><html><head>
<base href="https://cdn.example.com/">
<meta http-equiv="refresh" content="0;url=/evil">
<meta http-equiv="Content-Security-Policy" content="default-src *">
<link rel="stylesheet" href="/s/a.css">
<link rel="icon" href="/favicon.ico">
<link rel="preload" href="/x.js" as="script">
<style>.hero{background:url(/img/hero.png)}</style>
<script src="/app.js"></script>
<script>alert(1)</script>
</head>
<body onload="init()">
<article>
  <h1 onclick="hack()">标题</h1>
  <p>正文 <a href="/next">下一页</a> <a href="#sec">锚点</a></p>
  <a href="javascript:void(0)">js 链接</a>
  <img data-src="/img/lazy.jpg" src="data:image/gif;base64,R0lGOD" alt="lazy">
  <img src="//cdn.example.com/x.png" srcset="/x1.png 1x, /x2.png 2x">
  <picture><source srcset="/w.webp 1x"><img src="/w.jpg"></picture>
  <video src="/v.mp4" poster="/p.jpg" onerror="boom()"></video>
  <audio src="/a.mp3"></audio>
  <iframe src="https://evil.example/x"></iframe>
  <object data="/x.swf"></object>
  <embed src="/y.swf">
</article>
</body></html>"""

PAGE_URL = "https://example.com/post/1"


def test_removes_every_execution_vector() -> None:
    out = rewrite_page(PAGE, PAGE_URL)

    assert "<script" not in out.lower()
    assert "<iframe" not in out.lower()
    assert "<object" not in out.lower()
    assert "<embed" not in out.lower()
    assert "onload=" not in out.lower()
    assert "onclick=" not in out.lower()
    assert "onerror=" not in out.lower()
    assert "javascript:" not in out.lower()
    # 页面自带的 CSP / refresh 与我们下发的头冲突，必须一起清掉
    assert "http-equiv" not in out.lower()


def test_base_tag_is_removed_so_relative_urls_cannot_be_hijacked() -> None:
    """`<base>` 留着会让页面里的相对地址全部指向别的域，我们的代理地址也会被改。"""
    out = rewrite_page(PAGE, PAGE_URL)
    assert "<base" not in out.lower()


def test_images_go_through_media_proxy() -> None:
    out = rewrite_page(PAGE, PAGE_URL)
    assert "/api/media/proxy?url=https%3A%2F%2Fexample.com%2Fx1.png" in out
    assert "/api/media/proxy?url=https%3A%2F%2Fcdn.example.com%2Fx.png" in out


def test_lazy_image_is_promoted_to_src() -> None:
    """脚本被禁后 data-src 不会被提升，只能由我们在服务端代劳。"""
    out = rewrite_page(PAGE, PAGE_URL)
    assert "/api/media/proxy?url=https%3A%2F%2Fexample.com%2Fimg%2Flazy.jpg" in out


def test_stylesheet_and_media_use_their_own_endpoints() -> None:
    out = rewrite_page(PAGE, PAGE_URL)
    assert "/api/webpage/css?url=https%3A%2F%2Fexample.com%2Fs%2Fa.css" in out
    assert "/api/webpage/resource?url=https%3A%2F%2Fexample.com%2Fv.mp4" in out
    assert "/api/webpage/resource?url=https%3A%2F%2Fexample.com%2Fa.mp3" in out
    # 非样式表的 link（图标、preload）直接删掉，省掉无意义的请求
    assert "favicon" not in out
    assert "/x.js" not in out


def test_links_open_in_new_tab_without_opener() -> None:
    out = rewrite_page(PAGE, PAGE_URL)
    assert 'href="https://example.com/next"' in out
    assert 'target="_blank"' in out
    assert "noopener" in out
    # 锚点保留原样，才能在页内跳转
    assert 'href="#sec"' in out


def test_css_urls_are_absolute_against_the_stylesheet() -> None:
    """相对路径必须按样式表自身的地址解析，否则挂绝对域名后全 404。"""
    css = ".a{background:url(../img/a.png)} .b{background:url('/b.png')}"
    out = _rewrite_css_urls(css, "https://example.com/static/css/app.css")
    assert "/api/webpage/resource?url=https%3A%2F%2Fexample.com%2Fstatic%2Fimg%2Fa.png" in out
    assert "/api/webpage/resource?url=https%3A%2F%2Fexample.com%2Fb.png" in out


def test_data_uri_and_fragment_in_css_are_left_alone() -> None:
    css = ".a{background:url(data:image/png;base64,AAA)} .b{background:url(#grad)}"
    out = _rewrite_css_urls(css, "https://example.com/app.css")
    assert out == css


def test_inline_style_urls_are_rewritten_too() -> None:
    html = '<div style="background:url(/y.png)">hi</div>'
    out = rewrite_page(html, PAGE_URL)
    assert "/api/webpage/resource?url=https%3A%2F%2Fexample.com%2Fy.png" in out


def test_page_with_only_scripts_keeps_no_executable_content() -> None:
    out = rewrite_page(
        '<html><head><script src="/a.js"></script></head><body><script>x()</script></body></html>',
        PAGE_URL,
    )
    assert "<script" not in out.lower()


def test_sniff_resource_type_rejects_html() -> None:
    """HTML 绝不能被当作子资源下发——那等于开一个同源任意页代理。"""
    assert sniff_resource_type("text/html; charset=utf-8", "https://x/a.html") is None
    assert sniff_resource_type("text/html", "https://x/a.png") == "image/png"


def test_sniff_resource_type_accepts_fonts_and_media() -> None:
    assert sniff_resource_type("font/woff2", "https://x/a.woff2") == "font/woff2"
    assert sniff_resource_type("video/mp4", "https://x/a.mp4") == "video/mp4"
    assert sniff_resource_type("audio/mpeg", "https://x/a.mp3") == "audio/mpeg"


def test_sniff_resource_type_falls_back_to_extension() -> None:
    """有的 CDN 只给 application/octet-stream，只能按扩展名认。"""
    assert sniff_resource_type("application/octet-stream", "https://x/a.woff2") == "font/woff2"
    assert sniff_resource_type("", "https://x/a.woff") == "font/woff"
