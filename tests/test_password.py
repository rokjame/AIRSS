import pytest

from airss.auth.password import (
    PasswordError,
    hash_password,
    needs_rehash,
    verify_password,
)


def test_same_password_hashes_differently():
    """随机盐：同一密码两次哈希必须不同，否则相同密码可被批量识别。"""
    first = hash_password("correct horse battery staple")
    second = hash_password("correct horse battery staple")

    assert first != second
    assert verify_password("correct horse battery staple", first)
    assert verify_password("correct horse battery staple", second)


def test_wrong_password_is_rejected():
    stored = hash_password("s3cret-pass")
    assert not verify_password("s3cret-pas", stored)
    assert not verify_password("", stored)
    assert not verify_password("S3CRET-PASS", stored)


def test_hash_format_is_explicit():
    stored = hash_password("x")
    parts = stored.split("$")
    assert len(parts) == 6
    assert parts[0] == "scrypt"


def test_malformed_stored_hash_returns_false():
    """库里的值被截断或格式不对时不应抛异常，否则整个登录接口 500。"""
    for broken in ["", "plain", "scrypt$1$2$3", "bcrypt$1$2$3$abc$def", "$$$$$"]:
        assert verify_password("x", broken) is False


def test_empty_password_is_refused():
    with pytest.raises(PasswordError, match="密码不能为空"):
        hash_password("")


def test_unicode_password_roundtrip():
    stored = hash_password("密码🔐テスト")
    assert verify_password("密码🔐テスト", stored)
    assert not verify_password("密码🔐テスト ", stored)


def test_very_long_password_is_handled_quickly():
    """超长输入先过 sha256，否则 scrypt 会被拖到分钟级。"""
    long_password = "a" * 100_000
    stored = hash_password(long_password)
    assert verify_password(long_password, stored)


def test_needs_rehash_detects_weaker_parameters():
    assert needs_rehash(hash_password("x")) is False
    assert needs_rehash("scrypt$1024$8$1$c2FsdA==$a2V5") is True
    assert needs_rehash("bcrypt$1$2$3$a$b") is True
    assert needs_rehash("garbage") is True


def test_hash_uses_fresh_salt_each_time():
    salts = {hash_password("same", salt=None).split("$")[4] for _ in range(5)}
    assert len(salts) == 5
