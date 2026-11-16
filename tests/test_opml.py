import httpx
import pytest

from airss.feed.model import RawEntry
from airss.feed.store import (
    create_feed,
    find_feed_by_url,
    get_feed,
    save_entries,
    set_listed,
)
from airss.feed.urls import normalize_url
from airss.opml import export, parse
from airss.opml.import_ import import_entries
from airss.opml.parse import OpmlError
from airss.reader.subscriptions import list_subscriptions, subscribe
from airss.store.clock import to_iso

ISO = "2026-01-01T00:00:00.000000Z"

SIMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>subs</title></head>
  <body>
    <outline text="\xe6\x8a\x80\xe6\x9c\xaf">
      <outline text="Python" xmlUrl="https://example.com/py.xml"/>
      <outline text="\xe6\x95\xb0\xe6\x8d\xae\xe5\xba\x93">
        <outline text="PG" xmlUrl="https://example.com/pg.xml"/>
      </outline>
    </outline>
    <outline text="\xe6\x9c\xaa\xe5\x88\x86\xe7\xb1\xbb" xmlUrl="https://example.com/loose.xml"/>
  </body>
</opml>
"""


# ---------- 解析 ----------


def test_parses_nested_categories():
    entries = parse.parse(SIMPLE)
    by_url = {e.url: e for e in entries}
    assert by_url["https://example.com/py.xml"].category == "技术"
    assert by_url["https://example.com/pg.xml"].category == "技术/数据库"
    assert by_url["https://example.com/loose.xml"].category == ""


def test_title_falls_back_to_url():
    data = b'<opml><body><outline xmlUrl="https://example.com/a.xml"/></body></opml>'
    entries = parse.parse(data)
    assert entries[0].title == "https://example.com/a.xml"


def test_unescaped_ampersand_is_tolerated():
    data = b"""<opml version="2.0"><body>
      <outline text="Tom & Jerry" xmlUrl="https://example.com/a.xml?a=1&b=2"/>
    </body></opml>"""
    entries = parse.parse(data)
    assert entries[0].url == "https://example.com/a.xml?a=1&b=2"
    assert entries[0].title == "Tom & Jerry"


def test_already_escaped_entities_are_not_double_escaped():
    data = b"""<opml version="2.0"><body>
      <outline text="A &amp; B" xmlUrl="https://example.com/a.xml"/>
    </body></opml>"""
    entries = parse.parse(data)
    assert entries[0].title == "A & B"


def test_missing_xml_declaration_is_fine():
    data = b'<opml version="2.0"><body><outline xmlUrl="https://example.com/a.xml"/></body></opml>'
    assert len(parse.parse(data)) == 1


def test_gbk_file_is_decoded():
    text = '<?xml version="1.0" encoding="GBK"?><opml><body><outline text="中文源" xmlUrl="https://example.com/a.xml"/></body></opml>'
    entries = parse.parse(text.encode("gbk"))
    assert entries[0].title == "中文源"


def test_gbk_without_declaration_is_decoded():
    text = '<opml><body><outline text="中文源" xmlUrl="https://example.com/a.xml"/></body></opml>'
    entries = parse.parse(text.encode("gbk"))
    assert entries[0].title == "中文源"


def test_completely_broken_xml_falls_back_to_regex():
    data = b"""<opml><body>
      <outline text="A" xmlUrl="https://example.com/a.xml">
      <outline text="B" xmlUrl="https://example.com/b.xml">
    """  # 没闭合标签
    entries = parse.parse(data)
    assert {e.url for e in entries} == {"https://example.com/a.xml", "https://example.com/b.xml"}


def test_empty_file_raises():
    with pytest.raises(OpmlError, match="空的"):
        parse.parse(b"   ")


def test_non_opml_raises():
    with pytest.raises(OpmlError, match="无法解析"):
        parse.parse(b'{"json": true}')


def test_empty_opml_returns_no_entries():
    """合法但没有订阅，不算错误。"""
    assert parse.parse(b'<opml version="2.0"><body/></opml>') == []


def test_duplicate_urls_in_file_are_merged():
    data = b"""<opml><body>
      <outline xmlUrl="https://example.com/a.xml"/>
      <outline xmlUrl="https://EXAMPLE.com/a.xml"/>
    </body></opml>"""
    assert len(parse.parse(data)) == 1


def test_single_quoted_attributes_survive_regex_fallback():
    data = b"""<opml><body><outline text='A' xmlUrl='https://example.com/a.xml'>"""
    entries = parse.parse(data)
    assert entries[0].url == "https://example.com/a.xml"
    assert entries[0].title == "A"


# ---------- 导出 ----------


def test_export_restores_nesting():
    data = export.generate(
        [
            export.ExportEntry("https://example.com/py.xml", "Python", "技术"),
            export.ExportEntry("https://example.com/pg.xml", "PG", "技术/数据库"),
            export.ExportEntry("https://example.com/loose.xml", "散", ""),
        ]
    )
    entries = parse.parse(data)
    by_url = {e.url: e for e in entries}
    assert by_url["https://example.com/py.xml"].category == "技术"
    assert by_url["https://example.com/pg.xml"].category == "技术/数据库"
    assert by_url["https://example.com/loose.xml"].category == ""


def test_export_roundtrips_through_import_shape():
    original = [
        export.ExportEntry("https://a.com/1.xml", "一号", "阅读"),
        export.ExportEntry("https://a.com/2.xml", "二号", "阅读/深读"),
    ]
    entries = parse.parse(export.generate(original))
    assert [(e.url, e.category) for e in entries] == [
        ("https://a.com/1.xml", "阅读"),
        ("https://a.com/2.xml", "阅读/深读"),
    ]


def test_export_escapes_special_characters():
    data = export.generate([export.ExportEntry("https://a.com/x.xml?a=1&b=2", "A & B <tag>", "")])
    entries = parse.parse(data)
    assert entries[0].url == "https://a.com/x.xml?a=1&b=2"
    assert entries[0].title == "A & B <tag>"


def test_export_is_valid_opml():
    data = export.generate([export.ExportEntry("https://a.com/1.xml", "一")])
    assert b'version="2.0"' in data
    assert b"<opml" in data


# ---------- 导入 ----------


async def make_user(db, email="a@e.com", role="member") -> int:
    row = await db.fetch_one(
        "INSERT INTO users (email, email_lower, display_name, password_hash, role, created_at) "
        "VALUES (?, ?, '', 'x', ?, ?) RETURNING id",
        (email, email.lower(), role, ISO),
    )
    assert row is not None
    return int(row["id"])


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<title>Feed Title</title><link>https://example.com</link>
<item><title>One</title><link>https://example.com/1</link></item>
</channel></rss>"""


def client_for(urls: list[str], *, fail: set[str] | None = None) -> httpx.AsyncClient:
    """只为给定地址返回 RSS，其余返回 HTML，用来模拟"部分条目失效"。"""
    failing = fail or set()

    def handler(request: httpx.Request) -> httpx.Response:
        target = str(request.url)
        if target in failing:
            return httpx.Response(404, text="nope")
        if target in urls:
            return httpx.Response(200, content=RSS, headers={"content-type": "application/rss+xml"})
        return httpx.Response(200, text="<html><body>not a feed</body></html>")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_import_creates_subscriptions_with_categories(db, clock):
    user_id = await make_user(db)
    entries = [
        parse.OpmlEntry("https://a.com/1.xml", "一号", "技术"),
        parse.OpmlEntry("https://a.com/2.xml", "二号", "技术/深读"),
    ]
    async with client_for([e.url for e in entries]) as client:
        result = await import_entries(
            db,
            user_id=user_id,
            entries=entries,
            now=clock.now(),
            is_admin=False,
            client=client,
            resolver=_passthrough,
        )

    assert result.imported == 2
    subs = await list_subscriptions(db, user_id)
    assert {s.category for s in subs} == {"技术", "技术/深读"}


async def test_import_marks_failed_entries_and_keeps_going(db, clock):
    user_id = await make_user(db)
    entries = [
        parse.OpmlEntry("https://a.com/ok.xml", "好的", ""),
        parse.OpmlEntry("https://a.com/bad.xml", "坏的", ""),
    ]
    async with client_for(["https://a.com/ok.xml"], fail={"https://a.com/bad.xml"}) as client:
        result = await import_entries(
            db,
            user_id=user_id,
            entries=entries,
            now=clock.now(),
            is_admin=False,
            client=client,
            resolver=_passthrough,
        )

    assert result.imported == 1
    assert len(result.failed) == 1
    assert result.failed[0]["url"] == "https://a.com/bad.xml"
    assert await list_subscriptions(db, user_id)


async def test_import_skips_already_subscribed(db, clock):
    user_id = await make_user(db)
    entries = [parse.OpmlEntry("https://a.com/1.xml", "一号", "")]
    async with client_for([e.url for e in entries]) as client:
        first = await import_entries(
            db, user_id=user_id, entries=entries, now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )
        second = await import_entries(
            db, user_id=user_id, entries=entries, now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    assert first.imported == 1
    assert second.imported == 0
    assert second.skipped == 1
    assert len(await list_subscriptions(db, user_id)) == 1


async def test_import_reuses_public_feed_for_second_user(db, clock):
    """共享订阅的核心：第二个用户导同一个地址不该再建一个源。"""
    alice = await make_user(db, "alice@e.com", role="admin")
    bob = await make_user(db, "bob@e.com")
    entries = [parse.OpmlEntry("https://a.com/1.xml", "一号", "技术")]

    async with client_for([e.url for e in entries]) as client:
        await import_entries(
            db, user_id=alice, entries=entries, now=clock.now(), is_admin=True,
            client=client, resolver=_passthrough,
        )
        await import_entries(
            db, user_id=bob, entries=entries, now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    row = await db.fetch_one("SELECT COUNT(*) AS n FROM feeds")
    assert row is not None and row["n"] == 1
    assert len(await list_subscriptions(db, bob)) == 1


async def test_import_skips_delisted_public_feed(db, clock):
    """下架的公共源不该借导入绕过去（spec public-catalog）。"""
    admin = await make_user(db, "admin@e.com", role="admin")
    member = await make_user(db, "bob@e.com")
    entry = parse.OpmlEntry("https://a.com/1.xml", "一号", "")

    async with client_for([entry.url]) as client:
        await import_entries(
            db, user_id=admin, entries=[entry], now=clock.now(), is_admin=True,
            client=client, resolver=_passthrough,
        )

    feed = await find_feed_by_url(db, normalize_url(entry.url))
    assert feed is not None
    assert await set_listed(db, feed.id, False) is True

    async with client_for([entry.url]) as client:
        result = await import_entries(
            db, user_id=member, entries=[entry], now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    assert result.imported == 0
    assert result.failed and "下架" in result.failed[0]["reason"]
    assert await list_subscriptions(db, member) == []


async def test_import_still_skips_delisted_feed_for_existing_subscriber(db, clock):
    """已订阅者重新导入下架源只是"已存在"，不该报成失败。"""
    admin = await make_user(db, "admin@e.com", role="admin")
    member = await make_user(db, "bob@e.com")
    entry = parse.OpmlEntry("https://a.com/1.xml", "一号", "")

    async with client_for([entry.url]) as client:
        await import_entries(
            db, user_id=admin, entries=[entry], now=clock.now(), is_admin=True,
            client=client, resolver=_passthrough,
        )
        await import_entries(
            db, user_id=member, entries=[entry], now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    feed = await find_feed_by_url(db, normalize_url(entry.url))
    assert feed is not None
    await set_listed(db, feed.id, False)

    async with client_for([entry.url]) as client:
        again = await import_entries(
            db, user_id=member, entries=[entry], now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    assert again.failed == []
    assert again.skipped == 1
    assert len(await list_subscriptions(db, member)) == 1


async def test_import_member_gets_private_feed(db, clock):
    user_id = await make_user(db)
    entries = [parse.OpmlEntry("https://a.com/1.xml", "一号", "")]
    async with client_for([e.url for e in entries]) as client:
        await import_entries(
            db, user_id=user_id, entries=entries, now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    row = await db.fetch_one("SELECT visibility, owner_id FROM feeds")
    assert row is not None
    assert row["visibility"] == "private"
    assert row["owner_id"] == user_id


async def test_import_admin_gets_public_feed(db, clock):
    user_id = await make_user(db, role="admin")
    entries = [parse.OpmlEntry("https://a.com/1.xml", "一号", "")]
    async with client_for([e.url for e in entries]) as client:
        await import_entries(
            db, user_id=user_id, entries=entries, now=clock.now(), is_admin=True,
            client=client, resolver=_passthrough,
        )

    row = await db.fetch_one("SELECT visibility, owner_id FROM feeds")
    assert row is not None
    assert row["visibility"] == "public"
    assert row["owner_id"] is None


async def test_import_uses_fetched_title_not_opml_text(db, clock):
    """OPML 里的 text 常被别人改过名，用真实标题更可信。"""
    user_id = await make_user(db)
    entries = [parse.OpmlEntry("https://a.com/1.xml", "某人改的名字", "")]
    async with client_for([e.url for e in entries]) as client:
        await import_entries(
            db, user_id=user_id, entries=entries, now=clock.now(), is_admin=False,
            client=client, resolver=_passthrough,
        )

    row = await db.fetch_one("SELECT title FROM feeds")
    assert row is not None and row["title"] == "Feed Title"


async def test_import_invalid_url_is_reported(db, clock):
    user_id = await make_user(db)
    entries = [parse.OpmlEntry("mailto:a@b.com", "不是源", "")]
    result = await import_entries(
        db, user_id=user_id, entries=entries, now=clock.now(), is_admin=False,
        resolver=_passthrough,
    )
    assert result.imported == 0
    assert result.failed[0]["url"] == "mailto:a@b.com"


# ---------- 导出限于本人 ----------


async def test_export_only_contains_own_subscriptions(db, clock):
    alice = await make_user(db, "alice@e.com")
    bob = await make_user(db, "bob@e.com")

    a = await create_feed(
        db, url="https://a.com/1.xml", url_normalized=normalize_url("https://a.com/1.xml"),
        title="A 的源", link=None, source_type="rss", source_config={},
        visibility="private", owner_id=alice, now=clock.now(),
    )
    b = await create_feed(
        db, url="https://b.com/1.xml", url_normalized=normalize_url("https://b.com/1.xml"),
        title="B 的源", link=None, source_type="rss", source_config={},
        visibility="private", owner_id=bob, now=clock.now(),
    )
    await subscribe(db, user_id=alice, feed_id=a.id, category="技术", now=clock.now())
    await subscribe(db, user_id=bob, feed_id=b.id, category="生活", now=clock.now())

    data = await export.export_for_user(db, alice)
    entries = parse.parse(data)
    assert [e.url for e in entries] == ["https://a.com/1.xml"]
    assert entries[0].category == "技术"


async def test_export_uses_custom_title(db, clock):
    from airss.reader.subscriptions import set_custom_title

    user_id = await make_user(db)
    feed = await create_feed(
        db, url="https://a.com/1.xml", url_normalized=normalize_url("https://a.com/1.xml"),
        title="原名", link=None, source_type="rss", source_config={},
        visibility="private", owner_id=user_id, now=clock.now(),
    )
    await subscribe(db, user_id=user_id, feed_id=feed.id, now=clock.now())
    await set_custom_title(db, user_id=user_id, feed_id=feed.id, custom_title="我的名字")

    entries = parse.parse(await export.export_for_user(db, user_id))
    assert entries[0].title == "我的名字"


async def test_export_import_roundtrip_in_same_database(db, clock):
    """导出 → 清空订阅 → 重新导入，分类结构应一致。"""
    user_id = await make_user(db, role="admin")
    first = await create_feed(
        db, url="https://a.com/1.xml", url_normalized=normalize_url("https://a.com/1.xml"),
        title="一号", link=None, source_type="rss", source_config={},
        visibility="public", owner_id=None, now=clock.now(),
    )
    second = await create_feed(
        db, url="https://a.com/2.xml", url_normalized=normalize_url("https://a.com/2.xml"),
        title="二号", link=None, source_type="rss", source_config={},
        visibility="public", owner_id=None, now=clock.now(),
    )
    await subscribe(db, user_id=user_id, feed_id=first.id, category="技术", now=clock.now())
    await subscribe(db, user_id=user_id, feed_id=second.id, category="技术/深读", now=clock.now())

    data = await export.export_for_user(db, user_id)
    await db.execute("DELETE FROM subscriptions WHERE user_id = ?", (user_id,))

    entries = parse.parse(data)
    async with client_for([e.url for e in entries]) as client:
        result = await import_entries(
            db, user_id=user_id, entries=entries, now=clock.now(), is_admin=True,
            client=client, resolver=_passthrough,
        )

    assert result.imported == 2
    categories = {s.feed_id: s.category for s in await list_subscriptions(db, user_id)}
    assert categories == {first.id: "技术", second.id: "技术/深读"}


async def test_export_of_empty_subscription_list_is_valid_opml(db, clock):
    user_id = await make_user(db)
    data = await export.export_for_user(db, user_id)
    assert parse.parse(data) == []


def _passthrough(host, port=None, *args, **kwargs):
    """导入测试直接用 example.com 这类域名，绕过真实 DNS。"""
    _ = (host, port, args, kwargs)
    return [(2, 1, 6, "", ("93.184.216.34", 0))]
