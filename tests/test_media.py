"""图片代理与磁盘缓存。"""

from __future__ import annotations

import time

import httpx
import pytest

from airss.feed import media, ssrf
from tests.test_ssrf import fake_resolver

RESOLVER = fake_resolver({"img.example.com": ["93.184.216.34"]})

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
JPEG = b"\xff\xd8\xff" + b"0" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'

@pytest.fixture(autouse=True)
def _reset_counter():
    """目录占用是模块级缓存，每个用例都要从干净状态开始。"""
    media._total_bytes = None
    yield
    media._total_bytes = None


@pytest.fixture(autouse=True)
def _fake_dns(monkeypatch):
    """把 SSRF 校验里的 DNS 查询接到测试映射上。

    `fetch_media` 走的是 `fetch` → `check_url`，后者默认调用真实的
    `socket.getaddrinfo`。没有这个桩，用例会因为本机解析不了
    `img.example.com` 而失败——明明 HTTP 层已经被 MockTransport 接管了。
    """
    monkeypatch.setattr(ssrf.socket, "getaddrinfo", RESOLVER)


def _fresh_db(tmp_path):
    """settings 表来自迁移，建完库要跑一次 migrate。"""
    from airss.store import Database, migrate

    db = Database(tmp_path / "t.db")
    db.connect()
    migrate(db.write_conn)
    return db


def make_client(routes: dict[str, tuple[int, bytes, str]]):
    def handler(request: httpx.Request) -> httpx.Response:
        key = request.url.host + request.url.path
        for pattern, (status, body, content_type) in routes.items():
            if pattern in key:
                return httpx.Response(
                    status, content=body, headers={"content-type": content_type}
                )
        return httpx.Response(404, content=b"missing", headers={"content-type": "text/plain"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---- 类型判定 ----


def test_sniff_accepts_declared_bitmap_type():
    assert media.sniff_type(PNG, "image/png") == "image/png"


def test_sniff_rejects_svg_even_when_declared():
    """SVG 能带脚本，从本站域名返回等于开了个 XSS 口。"""
    assert media.sniff_type(SVG, "image/svg+xml") is None


def test_sniff_falls_back_to_magic_bytes():
    """图床常把 content-type 写成 octet-stream。"""
    assert media.sniff_type(PNG, "application/octet-stream") == "image/png"
    assert media.sniff_type(JPEG, "") == "image/jpeg"


def test_sniff_normalizes_common_wrong_types():
    assert media.sniff_type(JPEG, "image/jpg") == "image/jpeg"
    assert media.sniff_type(PNG, "image/x-png") == "image/png"


def test_sniff_rejects_html_disguised_as_image():
    assert media.sniff_type(b"<html><body>hi</body></html>", "image/png") is None


# ---- 抓取与缓存 ----


async def test_fetch_media_caches_to_disk(tmp_path):
    async with make_client({"img.example.com/a.png": (200, PNG, "image/png")}) as client:
        media._client = client
        first = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
        assert first is not None
        assert first.path.exists()
        assert first.content_type == "image/png"
        assert first.path.read_bytes() == PNG

        # 第二次必须命中磁盘：把客户端换成一个必然失败的，证明没有联网
        media._client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: pytest.fail("不该再联网"))
        )
        second = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
        assert second is not None
        assert second.path == first.path


async def test_expired_cache_is_refetched(tmp_path):
    async with make_client({"img.example.com/a.png": (200, PNG, "image/png")}) as client:
        media._client = client
        first = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
        assert first is not None
        # 把文件的修改时间拨到 10 天前
        old = time.time() - 10 * 86400
        import os

        os.utime(first.path, (old, old))

        second = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
        assert second is not None
        assert time.time() - second.path.stat().st_mtime < 60


async def test_svg_is_not_cached(tmp_path):
    async with make_client({"img.example.com/a.svg": (200, SVG, "image/svg+xml")}) as client:
        media._client = client
        result = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.svg", max_age_seconds=3600
        )
        assert result is None
        assert list(tmp_path.rglob("*")) == []


async def test_ssrf_target_is_refused(tmp_path):
    """走 fetch 的 SSRF 校验，内网地址不能被当成图片床。"""
    with pytest.raises(Exception):
        from airss.feed.ssrf import check_url

        check_url("http://169.254.169.254/latest/meta-data/", resolver=RESOLVER)


async def test_referer_is_forwarded(tmp_path):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("referer", ""))
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        media._client = client
        await media.fetch_media(
            tmp_path,
            url="https://img.example.com/a.png",
            referer="https://blog.example.com/post",
            max_age_seconds=3600,
        )
    assert seen == ["https://blog.example.com/post"]


async def test_different_urls_get_different_files(tmp_path):
    async with make_client(
        {"img.example.com/a.png": (200, PNG, "image/png"),
         "img.example.com/b.png": (200, JPEG, "image/jpeg")}
    ) as client:
        media._client = client
        a = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
        b = await media.fetch_media(
            tmp_path, url="https://img.example.com/b.png", max_age_seconds=3600
        )
    assert a is not None and b is not None
    assert a.path != b.path


# ---- 回收 ----


async def test_prune_removes_expired_files(tmp_path):
    async with make_client({"img.example.com/a.png": (200, PNG, "image/png")}) as client:
        media._client = client
        cached = await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
    assert cached is not None
    import os

    old = time.time() - 40 * 86400
    os.utime(cached.path, (old, old))

    freed = await media.prune(tmp_path, max_age_seconds=30 * 86400, max_bytes=10**9)
    assert freed == len(PNG)
    assert not cached.path.exists()


async def test_prune_respects_size_limit(tmp_path):
    """超出容量时按最旧优先删。"""
    payloads = {}
    routes = {}
    for index in range(3):
        name = f"/{index}.png"
        body = PNG + bytes([index]) * 1000
        payloads[name] = body
        routes[f"img.example.com{name}"] = (200, body, "image/png")

    async with make_client(routes) as client:
        media._client = client
        cached = []
        for name in payloads:
            item = await media.fetch_media(
                tmp_path, url=f"https://img.example.com{name}", max_age_seconds=10**9
            )
            assert item is not None
            cached.append(item)
            # 拉开修改时间，保证"最旧优先"的判定是确定的
            stamp = time.time() - (3 - len(cached)) * 100
            import os

            os.utime(item.path, (stamp, stamp))

    # 容量只够放一个文件
    freed = await media.prune(
        tmp_path, max_age_seconds=10**9, max_bytes=len(PNG) + 1001
    )
    assert freed > 0
    remaining = [p for p in tmp_path.rglob("*.png")]
    assert len(remaining) == 1
    # 留下的是最新的那个
    assert remaining[0] == cached[-1].path


async def test_force_refetch_does_not_inflate_total_bytes(tmp_path):
    """force 刷新会覆盖同一个文件，占用统计不能把旧尺寸再算一遍。

    只加不减的话，每次强制刷新都让 `_total_bytes` 虚涨一份，跑到配额就
    触发 prune，把完全没用满的缓存删掉。
    """
    bigger = PNG + b"1" * 400
    async with make_client({"img.example.com/a.png": (200, PNG, "image/png")}) as client:
        media._client = client
        await media.fetch_media(tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600)
        assert await media.total_bytes(tmp_path) == len(PNG)

        # 源站换了更大的图，强制重抓
        media._client = make_client(
            {"img.example.com/a.png": (200, bigger, "image/png")}
        )
        async with media._client as client:
            media._client = client
            await media.fetch_media(
                tmp_path,
                url="https://img.example.com/a.png",
                max_age_seconds=3600,
                force=True,
            )

    assert await media.total_bytes(tmp_path) == len(bigger)


async def test_refetch_with_changed_type_removes_stale_file(tmp_path):
    """源站把 png 换成了 jpg：旧扩展名的文件要删掉，否则它永远不计入任何统计。"""
    jpeg = JPEG + b"2" * 100
    async with make_client({"img.example.com/a": (200, PNG, "image/png")}) as client:
        media._client = client
        first = await media.fetch_media(
            tmp_path, url="https://img.example.com/a", max_age_seconds=3600
        )
    assert first is not None and first.path.suffix == ".png"

    async with make_client({"img.example.com/a": (200, jpeg, "image/jpeg")}) as client:
        media._client = client
        second = await media.fetch_media(
            tmp_path, url="https://img.example.com/a", max_age_seconds=3600, force=True
        )

    assert second is not None and second.path.suffix == ".jpg"
    assert not first.path.exists(), "换了扩展名后旧文件应当被删掉"
    assert await media.total_bytes(tmp_path) == len(jpeg)


async def test_prune_does_not_double_count_freed_bytes(tmp_path):
    """过期清理腾出的空间不能从容量配额里再扣一次。

    两个过期文件 + 一个新鲜文件，配额足以容纳新鲜文件：删掉过期的之后
    磁盘占用已经合规，新鲜的那个必须留下。
    """
    routes = {}
    bodies = {}
    for index in range(3):
        name = f"/{index}.png"
        body = PNG + bytes([index]) * 1000
        bodies[name] = body
        routes[f"img.example.com{name}"] = (200, body, "image/png")

    async with make_client(routes) as client:
        media._client = client
        cached = []
        for name in bodies:
            item = await media.fetch_media(
                tmp_path, url=f"https://img.example.com{name}", max_age_seconds=10**9
            )
            assert item is not None
            cached.append(item)

    import os

    old = time.time() - 40 * 86400
    fresh = cached[-1]
    # 前两个过期，最后一个新鲜
    for item in cached[:-1]:
        os.utime(item.path, (old, old))

    freed = await media.prune(
        tmp_path, max_age_seconds=30 * 86400, max_bytes=fresh.size + 10
    )

    assert freed == sum(item.size for item in cached[:-1])
    assert fresh.path.exists(), "配额够用时不该再删新鲜文件"
    assert len(list(tmp_path.rglob("*.png"))) == 1


async def test_prune_on_missing_dir_is_noop(tmp_path):
    freed = await media.prune(
        tmp_path / "nope", max_age_seconds=3600, max_bytes=10**6
    )
    assert freed == 0


# ---- 配置 ----


async def test_config_defaults_to_disabled(tmp_path):
    db = _fresh_db(tmp_path)
    try:
        config = await media.load_config(db)
        assert config.enabled is False
        assert config.max_size_mb == media.DEFAULT_MAX_SIZE_MB
        assert config.max_age_days == media.DEFAULT_MAX_AGE_DAYS
    finally:
        db.close()


async def test_config_is_clamped(tmp_path):
    db = _fresh_db(tmp_path)
    try:
        config = await media.save_config(
            db, enabled=True, max_size_mb=1, max_age_days=10000
        )
        assert config.enabled is True
        assert config.max_size_mb == media.MIN_MAX_SIZE_MB
        assert config.max_age_days == media.MAX_MAX_AGE_DAYS
    finally:
        db.close()


async def test_stats_reports_usage(tmp_path):
    async with make_client({"img.example.com/a.png": (200, PNG, "image/png")}) as client:
        media._client = client
        await media.fetch_media(
            tmp_path, url="https://img.example.com/a.png", max_age_seconds=3600
        )
    config = media.MediaConfig(enabled=True, max_size_mb=200, max_age_days=7)
    data = await media.stats(tmp_path, config)
    assert data["file_count"] == 1
    assert data["used_bytes"] == len(PNG)
