"""标题清洗：平台后缀、附件名、标签行。"""

from airss.feed.titles import clean_feed_title, derive_title, has_meaningful_text


def test_platform_suffix_is_stripped_only_when_author_matches():
    assert clean_feed_title("校长读报 - Telegram Channel", "校长读报") == "校长读报"
    # author 对不上就不动，避免把「BBC - 中文」这类真标题改坏
    assert clean_feed_title("纽约时报 - Telegram Channel", "别的名字") == (
        "纽约时报 - Telegram Channel"
    )
    assert clean_feed_title("", "校长读报") == ""
    assert clean_feed_title("校长读报", "") == "校长读报"


def test_attachment_file_name_is_not_a_real_title():
    """Telegram「文件」帖的标题就是文件名加体积，没有信息量。"""
    assert has_meaningful_text("📄 风口研报20261124-5.png - 3.3 MB") is False
    assert has_meaningful_text("📄 01a20e12-4ddd-7b7d-86e5-48370ad93db5.jpg - 157.3 KB") is False
    assert has_meaningful_text("📄 报告.pdf - 900 B") is False


def test_normal_title_still_counts():
    assert has_meaningful_text("美国 11 月里奇蒙德联储制造业指数 3，前值为-2。") is True
    # 名字里带 .png 但整句是正文，不该被当成附件名
    assert has_meaningful_text("研究人员发布了 chart.png 的说明文档") is True
    assert has_meaningful_text("") is False


def test_derive_title_skips_attachment_lead():
    """摘要开头是「文件名 + 体积」，推导标题时要先削掉它。"""
    summary = (
        "机构调研20261124-2.png292 KB【机构调研】这家公司300吨KrF/ArF光刻胶量产产线投产，"
        "玻璃基板专用软抛光垫实现先进封装应用商业化突破#鼎龙股份"
    )
    title = derive_title(summary)
    assert title.startswith("【机构调研】")
    assert ".png" not in title
    assert "292 KB" not in title
    assert "#鼎龙股份" not in title


def test_derive_title_keeps_text_when_no_attachment_lead():
    assert derive_title("乌克兰已在4天内连续3次袭击克里米亚大桥。") == (
        "乌克兰已在4天内连续3次袭击克里米亚大桥。"
    )
    assert derive_title("") == ""
    assert derive_title("#只有标签 #没有正文") == ""
