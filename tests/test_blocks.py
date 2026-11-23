"""段落还原：把扁平正文切成 <p>。

规则只看结构、不认站点——这一组用例故意全用「普通网站」的 HTML，不出现
任何 Telegram 字样，确保逻辑没有被某个来源绑住。
"""

from airss.feed.blocks import needs_paragraph_recovery, plain_text, recover_paragraphs


def test_detects_br_separated_flat_body():
    assert needs_paragraph_recovery("第一段<br>第二段<br>第三段") is True


def test_detects_single_br_between_two_paragraphs():
    """两段短文只有一个 <br>，也算扁平。"""
    assert needs_paragraph_recovery("第一段<br>第二段") is True


def test_detects_div_only_body():
    """每段裹一层 <div>、一个 <p> 都没有。"""
    assert needs_paragraph_recovery("<div>第一段</div><div>第二段</div>") is True


def test_leaves_normal_paragraph_body_alone():
    html = "<p>第一段</p><p>第二段</p><p>第三段</p>"
    assert needs_paragraph_recovery(html) is False
    assert recover_paragraphs(html) == html


def test_treats_paragraph_full_of_br_as_flat():
    """一个 <p> 里塞满 <br>：整块仍是一段，缩进只作用在最外层。"""
    assert needs_paragraph_recovery("<p>第一段<br>第二段<br>第三段</p>") is True


def test_ignores_empty_or_media_only_fragment():
    assert needs_paragraph_recovery(None) is False
    assert needs_paragraph_recovery("") is False
    assert needs_paragraph_recovery("<img src='a.png'>") is False


def test_splits_br_into_paragraphs():
    result = recover_paragraphs("第一段文字。<br>第二段文字。<br>第三段文字。")
    assert result == "<p>第一段文字。</p><p>第二段文字。</p><p>第三段文字。</p>"


def test_drops_empty_segments():
    """连续 <br> 与只剩空白的段不产生空段落。"""
    result = recover_paragraphs("第一段。<br><br>   <br>第二段。")
    assert result == "<p>第一段。</p><p>第二段。</p>"


def test_keeps_inline_markup_inside_paragraph():
    result = recover_paragraphs('带<a href="/x">链接</a>与<b>粗体</b>的一段。<br>第二段。')
    assert result == '<p>带<a href="/x">链接</a>与<b>粗体</b>的一段。</p><p>第二段。</p>'


def test_does_not_nest_kept_block_elements():
    """引用块自己就是一段，不能再包一层 <p>。"""
    result = recover_paragraphs("开头的话。<blockquote>被引用的一句。</blockquote>后面的话。")
    assert "<p><blockquote>" not in result
    assert "<blockquote>被引用的一句。</blockquote>" in result
    assert "<p>开头的话。</p>" in result
    assert "<p>后面的话。</p>" in result


def test_keeps_lists_and_headings_verbatim():
    result = recover_paragraphs("<div>前言</div><ul><li>甲</li><li>乙</li></ul><h2>小标题</h2><div>正文</div>")
    assert "<ul><li>甲</li><li>乙</li></ul>" in result
    assert "<h2>小标题</h2>" in result
    assert "<p>前言</p>" in result
    assert "<p>正文</p>" in result


def test_unwraps_nested_divs_into_paragraphs():
    result = recover_paragraphs("<div><div>第一段。</div><div>第二段。</div></div>")
    assert result == "<p>第一段。</p><p>第二段。</p>"


def test_span_does_not_break_paragraph():
    """span 是行内的，拆开后不能断段。"""
    result = recover_paragraphs("前半<span>中间</span>后半<br>第二段。")
    assert result == "<p>前半<span>中间</span>后半</p><p>第二段。</p>"


def test_paragraph_without_br_is_one_paragraph():
    result = recover_paragraphs("<p>单独一段。</p>")
    assert result == "<p>单独一段。</p>"


def test_media_only_block_is_not_wrapped_in_paragraph():
    """纯图片段包进 <p> 会吃一个首行缩进，还会被段距推开。"""
    result = recover_paragraphs('文字一段。<br><img src="a.png"><br>文字二段。')
    assert "<p><img" not in result
    assert '<img src="a.png">' in result
    assert "<p>文字一段。</p>" in result


# ---------- 摊成纯文本 ----------


def test_plain_text_keeps_paragraph_breaks_as_blank_lines():
    """AI 摘要按空行累加段落，段落边界必须留住。"""
    assert plain_text("<p>第一段。</p><p>第二段。</p>") == "第一段。\n\n第二段。"


def test_plain_text_splits_on_br_and_div():
    assert plain_text("第一段。<br>第二段。") == "第一段。\n\n第二段。"
    assert plain_text("<div>第一段。</div><div>第二段。</div>") == "第一段。\n\n第二段。"


def test_plain_text_unescapes_entities_and_squashes_spaces():
    assert plain_text("<p>甲 &amp; 乙</p>") == "甲 & 乙"
    assert plain_text("<p>  多   空格  </p>") == "多 空格"


def test_plain_text_joins_inline_tags_without_breaking_line():
    """行内标签两侧的文字属于同一段，不能被拆开。"""
    assert plain_text("<p>前半<strong>中间</strong>后半</p>") == "前半 中间 后半"


def test_plain_text_of_empty_or_media_only_html_is_empty():
    assert plain_text("") == ""
    assert plain_text(None) == ""
    assert plain_text('<img src="a.png">') == ""


def test_plain_text_drops_blank_lines():
    assert plain_text("<p>第一段。</p><p></p><p>  </p><p>第二段。</p>") == "第一段。\n\n第二段。"
