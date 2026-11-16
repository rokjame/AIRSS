"""密码哈希。

用标准库的 scrypt：内存硬、并行化代价高，参数可以显式写死，
不需要额外依赖。哈希串自带参数，未来调参时旧密码仍可校验。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

# scrypt 参数。n 必须是 2 的幂；n=2^15, r=8, p=1 约耗 32MB 内存、
# 单次 50-80ms，足以让离线爆破变慢，又不至于拖慢登录接口。
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32
ALGORITHM = "scrypt"


class PasswordError(ValueError):
    """密码不合规。"""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """返回 `scrypt$n$r$p$salt$key` 格式的字符串。

    参数写进哈希串，是为了将来提高 n 时不必强制所有人重置密码：
    校验时用字符串里的参数，新密码用当前参数。
    """
    if not password:
        raise PasswordError("密码不能为空")
    # 先做一次 sha256 压缩长度，避免超长密码把 scrypt 拖成分钟级
    normalized = hashlib.sha256(password.encode("utf-8")).digest()
    salt = salt or secrets.token_bytes(SALT_BYTES)
    key = hashlib.scrypt(
        normalized,
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_N * SCRYPT_R * 256,
        dklen=KEY_BYTES,
    )
    return f"{ALGORITHM}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码。任何格式问题都返回 False，不抛异常，避免泄露内部状态。"""
    try:
        algorithm, n_raw, r_raw, p_raw, salt_raw, key_raw = stored.split("$")
        if algorithm != ALGORITHM:
            return False
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        salt, expected = _unb64(salt_raw), _unb64(key_raw)
    except (ValueError, TypeError):
        return False

    normalized = hashlib.sha256(password.encode("utf-8")).digest()
    try:
        actual = hashlib.scrypt(
            normalized,
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=n * r * 256,
            dklen=len(expected),
        )
    except (ValueError, MemoryError):
        return False
    # 用常数时间比较，避免按字节提前返回泄露信息
    return hmac.compare_digest(actual, expected)


def needs_rehash(stored: str) -> bool:
    """参数低于当前默认值时提示调用方在登录成功后重算。"""
    try:
        algorithm, n_raw, r_raw, p_raw, _, _ = stored.split("$")
    except ValueError:
        return True
    if algorithm != ALGORITHM:
        return True
    try:
        return (int(n_raw), int(r_raw), int(p_raw)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except ValueError:
        return True
