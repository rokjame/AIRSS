import pytest

from airss.auth import service
from airss.auth.tokens import COOKIE_NAME, generate_token, hash_token
from airss.store import Database, FrozenClock

STRONG = "a-long-enough-password"


async def register(db: Database, clock: FrozenClock, email: str = "a@example.com"):
    return await service.register(db, clock, email=email, password=STRONG)


async def test_first_user_becomes_admin(db: Database, clock: FrozenClock):
    user = await register(db, clock)
    assert user.role == "admin"


async def test_second_user_is_member(db: Database, clock: FrozenClock):
    await register(db, clock, "first@example.com")
    second = await register(db, clock, "second@example.com")
    assert second.role == "member"


async def test_email_is_case_insensitive(db: Database, clock: FrozenClock):
    await register(db, clock, "Mixed@Example.COM")
    with pytest.raises(service.EmailTaken):
        await register(db, clock, "mixed@example.com")


async def test_short_password_is_rejected(db: Database, clock: FrozenClock):
    with pytest.raises(service.AuthError, match="至少 8 位"):
        await service.register(db, clock, email="x@example.com", password="short")


async def test_invalid_email_is_rejected(db: Database, clock: FrozenClock):
    for bad in ["no-at-sign", "@example.com", "a@b", "a b@example.com", ""]:
        with pytest.raises(service.AuthError, match="邮箱"):
            await service.register(db, clock, email=bad, password=STRONG)


async def test_registration_can_be_closed(db: Database, clock: FrozenClock):
    await register(db, clock, "admin@example.com")
    await service.set_registration_open(db, open_=False, now=clock.now())

    with pytest.raises(service.RegistrationClosed):
        await service.register(db, clock, email="other@example.com", password=STRONG)


async def test_first_user_can_register_even_when_closed(db: Database, clock: FrozenClock):
    """置空库上 registration_open=0 时，首个用户仍要能创建——否则实例永久无法登录。"""
    await service.set_registration_open(db, open_=False, now=clock.now())
    user = await service.register(db, clock, email="admin@example.com", password=STRONG)
    assert user.role == "admin"


async def test_login_returns_token(db: Database, clock: FrozenClock):
    await register(db, clock, "a@example.com")
    result = await service.login(db, clock, email="a@example.com", password=STRONG, ttl_days=30)

    assert result.token
    assert len(result.token) > 30
    assert result.user.email == "a@example.com"


async def test_login_accepts_different_case_email(db: Database, clock: FrozenClock):
    await register(db, clock, "a@example.com")
    result = await service.login(db, clock, email="A@Example.com", password=STRONG, ttl_days=30)
    assert result.user.email == "a@example.com"


async def test_login_failure_is_indistinguishable(db: Database, clock: FrozenClock):
    """不存在的邮箱与错误密码必须给出同一条错误，否则可以枚举账号。"""
    await register(db, clock, "a@example.com")

    with pytest.raises(service.InvalidCredentials) as wrong_password:
        await service.login(db, clock, email="a@example.com", password="wrong-pass", ttl_days=30)
    with pytest.raises(service.InvalidCredentials) as no_such_user:
        await service.login(db, clock, email="nobody@example.com", password=STRONG, ttl_days=30)

    assert wrong_password.value.message == no_such_user.value.message
    assert wrong_password.value.status == no_such_user.value.status == 401


async def test_session_resolves_to_user(db: Database, clock: FrozenClock):
    user = await register(db, clock, "a@example.com")
    result = await service.login(db, clock, email="a@example.com", password=STRONG, ttl_days=30)

    resolved = await service.resolve_session(db, clock, result.token)
    assert resolved is not None
    assert resolved.id == user.id


async def test_token_is_not_stored_in_plaintext(db: Database, clock: FrozenClock):
    await register(db, clock, "a@example.com")
    result = await service.login(db, clock, email="a@example.com", password=STRONG, ttl_days=30)

    row = await db.fetch_one("SELECT token_hash FROM sessions")
    assert row is not None
    assert row["token_hash"] != result.token
    assert row["token_hash"] == hash_token(result.token)


async def test_expired_session_is_rejected(db: Database, clock: FrozenClock):
    await register(db, clock, "a@example.com")
    result = await service.login(db, clock, email="a@example.com", password=STRONG, ttl_days=1)

    clock.advance(days=2)
    assert await service.resolve_session(db, clock, result.token) is None


async def test_logout_revokes_session(db: Database, clock: FrozenClock):
    await register(db, clock, "a@example.com")
    result = await service.login(db, clock, email="a@example.com", password=STRONG, ttl_days=30)

    await service.logout(db, clock, result.token)
    assert await service.resolve_session(db, clock, result.token) is None


async def test_unknown_and_empty_tokens_resolve_to_none(db: Database, clock: FrozenClock):
    assert await service.resolve_session(db, clock, None) is None
    assert await service.resolve_session(db, clock, "") is None
    assert await service.resolve_session(db, clock, generate_token()) is None


async def test_password_hash_upgraded_on_login(db: Database, clock: FrozenClock, monkeypatch):
    """旧参数的哈希应在登录成功后自动重算。"""
    from airss.auth import password as pw

    user = await service.register(db, clock, email="a@example.com", password=STRONG)

    # 用更弱的参数生成一份合法哈希，模拟历史数据
    monkeypatch.setattr(pw, "SCRYPT_N", 2**10)
    weak = pw.hash_password(STRONG)
    monkeypatch.undo()
    assert "$1024$" in weak
    await db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (weak, user.id))

    await service.login(db, clock, email="a@example.com", password=STRONG, ttl_days=30)

    row = await db.fetch_one("SELECT password_hash FROM users WHERE id = ?", (user.id,))
    assert "$32768$" in row["password_hash"]
    assert pw.verify_password(STRONG, row["password_hash"])
