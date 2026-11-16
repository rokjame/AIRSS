import pytest

from airss.feed.model import FeedFormatError
from airss.feed.source import (
    TYPE_RSS,
    TYPE_SCRIPT,
    TYPE_XPATH,
    ParseRequest,
    build_source,
)
from tests.fixtures_feeds import RSS_2
from tests.fixtures_xpath import BLOG_HTML, CONFIG, SIMPLE_HTML


def request(body: str, url: str = "https://blog.example.com/") -> ParseRequest:
    return ParseRequest(body=body.encode(), content_type="text/html", url=url)


def test_build_source_returns_matching_adapter():
    assert build_source(TYPE_RSS).type == "rss"
    assert build_source(TYPE_XPATH).type == "xpath"
    assert build_source(TYPE_SCRIPT).type == "script"


def test_unknown_source_type_is_rejected():
    with pytest.raises(FeedFormatError, match="未知的源类型"):
        build_source("graphql")


def test_rss_source_parses():
    feed = build_source(TYPE_RSS).parse(request(RSS_2), {})
    assert len(feed.entries) == 2


def test_xpath_source_extracts_entries():
    feed = build_source(TYPE_XPATH).parse(request(BLOG_HTML), CONFIG)
    assert len(feed.entries) == 2

    first = feed.entries[0]
    # 相对链接要按 base_url 补全，否则入库后点不开
    assert first.url == "https://blog.example.com/posts/1"
    assert first.title == "第一篇文章"
    assert first.published_at is not None
    assert first.published_at.year == 2026
    assert first.summary == "摘要一"


def test_xpath_accepts_absolute_links():
    feed = build_source(TYPE_XPATH).parse(request(BLOG_HTML), CONFIG)
    assert feed.entries[1].url == "https://blog.example.com/posts/2"


def test_xpath_parses_space_separated_datetime():
    entry = build_source(TYPE_XPATH).parse(request(BLOG_HTML), CONFIG).entries[1]
    assert entry.published_at is not None
    assert entry.published_at.month == 1
    assert entry.published_at.day == 4


def test_xpath_missing_required_rule_lists_field():
    with pytest.raises(FeedFormatError) as exc:
        build_source(TYPE_XPATH).parse(request(BLOG_HTML), {"item": "article.post"})
    assert "title" in str(exc.value)
    assert "link" in str(exc.value)


def test_xpath_selector_matching_nothing_is_reported():
    with pytest.raises(FeedFormatError, match="站点结构变了"):
        build_source(TYPE_XPATH).parse(request(BLOG_HTML), {**CONFIG, "item": "div.nothing"})


def test_xpath_self_attribute_selector():
    """`@href` 用于 item 本身是链接的情况。"""
    config = {"item": "li a", "title": "self", "link": "@href"}
    feed = build_source(TYPE_XPATH).parse(request(SIMPLE_HTML), config)
    assert [e.title for e in feed.entries] == ["A", "B"]
    assert feed.entries[0].url == "https://blog.example.com/a"


def test_script_source_parses_json_array():
    body = '[{"title":"T1","url":"https://x/1","id":"g1"}]'
    feed = build_source(TYPE_SCRIPT).parse(request(body), {})
    assert len(feed.entries) == 1
    assert feed.entries[0].guid == "g1"


def test_script_source_parses_json_object_with_items():
    body = '{"items":[{"title":"T1","link":"https://x/1"}]}'
    feed = build_source(TYPE_SCRIPT).parse(request(body), {})
    assert feed.entries[0].url == "https://x/1"


def test_script_source_falls_back_to_rss():
    feed = build_source(TYPE_SCRIPT).parse(request(RSS_2), {})
    assert len(feed.entries) == 2


def test_script_source_rejects_garbage():
    with pytest.raises(FeedFormatError, match="既不是 JSON 也不是 RSS"):
        build_source(TYPE_SCRIPT).parse(request("just some text"), {})
