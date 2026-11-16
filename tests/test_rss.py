import pytest

from airss.feed.model import FeedFormatError
from airss.feed.rss import parse
from tests.fixtures_feeds import ATOM, BROKEN_XML, HTML_PAGE, RSS_2


def test_parses_rss2_channel_fields():
    feed = parse(RSS_2.encode())
    assert feed.title == "Example Feed"
    assert feed.link == "https://example.com"
    assert feed.description == "示例源"


def test_parses_rss2_entries():
    feed = parse(RSS_2.encode())
    assert len(feed.entries) == 2

    first = feed.entries[0]
    assert first.title == "第一篇"
    assert first.url == "https://example.com/posts/1"
    assert first.guid == "post-1"
    assert first.author is not None and "alice" in first.author
    assert first.published_at is not None
    assert first.published_at.year == 2026
    assert first.audio_url == "https://example.com/a.mp3"


def test_summary_has_tags_stripped():
    entry = parse(RSS_2.encode()).entries[0]
    assert entry.summary is not None
    assert "<" not in entry.summary
    assert "摘要" in entry.summary


def test_missing_published_at_is_none():
    """缺失时间不能瞎猜，交给入库层用抓取时刻填充并做标记。"""
    second = parse(RSS_2.encode()).entries[1]
    assert second.published_at is None
    assert second.guid is None


def test_parses_atom_entries():
    feed = parse(ATOM.encode())
    assert feed.title == "Atom 示例"
    assert len(feed.entries) == 1

    entry = feed.entries[0]
    assert entry.title == "Atom 文章"
    assert entry.url == "https://atom.example.com/1"
    assert entry.guid == "tag:atom.example.com,2026:1"
    assert entry.published_at is not None
    assert entry.published_at.isoformat().startswith("2026-01-03T08:30")


def test_atom_content_and_image_extracted():
    entry = parse(ATOM.encode()).entries[0]
    assert entry.content_html is not None and "正文" in entry.content_html
    assert entry.image_url == "https://atom.example.com/cover.png"


def test_html_response_is_rejected_with_readable_message():
    with pytest.raises(FeedFormatError) as exc:
        parse(HTML_PAGE.encode())
    assert "RSS/Atom" in str(exc.value)
    assert "XPath" in str(exc.value)


def test_broken_xml_still_parses_entries():
    """真实世界大量源的 XML 有瑕疵，只要条目能读出来就该继续。"""
    feed = parse(BROKEN_XML.encode())
    assert len(feed.entries) == 1
    assert "未转义" in feed.entries[0].title


def test_empty_body_is_rejected():
    with pytest.raises(FeedFormatError):
        parse(b"")
