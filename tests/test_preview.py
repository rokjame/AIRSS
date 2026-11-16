import httpx
import pytest

from airss.feed.preview import PreviewError, preview
from tests.fixtures_feeds import ATOM, HTML_PAGE, RSS_2
from tests.test_ssrf import fake_resolver

RESOLVER = fake_resolver({"example.com": ["93.184.216.34"]})


def client_serving(body: str, content_type: str = "application/rss+xml"):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body.encode(), headers={"content-type": content_type})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_preview_returns_title_and_samples():
    async with client_serving(RSS_2) as client:
        result = await preview("https://example.com/feed", client=client, resolver=RESOLVER)

    assert result.title
    assert result.entry_count >= 1
    assert len(result.entries) <= 5
    assert result.entries[0].title


async def test_preview_normalizes_url():
    async with client_serving(RSS_2) as client:
        result = await preview("http://EXAMPLE.com/feed/?utm_source=x", client=client, resolver=RESOLVER)

    assert result.url_normalized == "https://example.com/feed"


async def test_preview_accepts_atom():
    async with client_serving(ATOM, "application/atom+xml") as client:
        result = await preview("https://example.com/atom", client=client, resolver=RESOLVER)

    assert result.entry_count >= 1


async def test_html_page_is_rejected():
    async with client_serving(HTML_PAGE, "text/html") as client:
        with pytest.raises(PreviewError, match="不像订阅源"):
            await preview("https://example.com/", client=client, resolver=RESOLVER)


async def test_empty_url_is_rejected():
    with pytest.raises(PreviewError, match="请填写"):
        await preview("  ")


async def test_invalid_scheme_is_rejected():
    with pytest.raises(PreviewError):
        await preview("mailto:a@b.com")


async def test_network_error_becomes_readable_message():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PreviewError, match="无法建立连接"):
            await preview("https://example.com/feed", client=client, resolver=RESOLVER)


async def test_private_address_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=RSS_2.encode())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PreviewError):
            await preview("http://127.0.0.1/feed", client=client)


async def test_preview_does_not_write_to_database(db, clock):
    """预览是只读操作，任何情况下都不该产生源或文章。"""
    async with client_serving(RSS_2) as client:
        await preview("https://example.com/feed", client=client, resolver=RESOLVER)

    feed_count = await db.fetch_one("SELECT COUNT(*) AS n FROM feeds")
    article_count = await db.fetch_one("SELECT COUNT(*) AS n FROM articles")
    assert feed_count is not None and feed_count["n"] == 0
    assert article_count is not None and article_count["n"] == 0


async def test_preview_script_source_runs_script(tmp_path):
    """脚本源的预览要真的执行脚本，而不是去抓 url。"""
    root = tmp_path / "scripts"
    root.mkdir()
    (root / "feed.py").write_text(
        "print('''<?xml version=\"1.0\"?><rss version=\"2.0\"><channel>"
        "<title>脚本源</title>"
        "<item><title>甲</title><link>https://example.com/a</link></item>"
        "</channel></rss>''')",
        encoding="utf-8",
    )

    result = await preview(
        "https://example.com/script",
        source_type="script",
        source_config={"script": "feed.py"},
        data_dir=tmp_path,
    )

    assert result.title == "脚本源"
    assert result.entry_count == 1


async def test_preview_script_without_data_dir_is_rejected():
    with pytest.raises(PreviewError, match="数据目录"):
        await preview(
            "https://example.com/script",
            source_type="script",
            source_config={"script": "feed.py"},
        )


async def test_preview_script_error_becomes_readable_message(tmp_path):
    root = tmp_path / "scripts"
    root.mkdir()
    (root / "missing.py").write_text("", encoding="utf-8")
    (root / "missing.py").unlink()

    with pytest.raises(PreviewError, match="不存在"):
        await preview(
            "https://example.com/script",
            source_type="script",
            source_config={"script": "missing.py"},
            data_dir=tmp_path,
        )
