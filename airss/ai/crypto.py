"""实例密钥的加密存储。

AI 服务商的 API key 必须落在数据库里（管理员在界面上配置，不能要求改环境变量），
而数据库文件经常被顺手复制到别处——备份、排障、截图、发给别人看。
所以密钥不能以明文存在于库中。

这里的做法是用一把存放在数据目录的主密钥加密：主密钥与数据库分开存放，
只拿到库文件的人无法还原出密钥。主密钥首次使用时自动生成。

这个方案防的是"库文件泄露"，不防"整个数据目录被拿走"——后者等价于
服务器被攻破，任何本地加密都无能为力。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)

KEY_FILENAME = "secret.key"
PREFIX = "fernet:"
MASK = "****"


class SecretError(RuntimeError):
    """主密钥不可用或密文无法解开。"""


def mask_secret(value: str) -> str:
    """给界面回显用的掩码。保留首尾各 4 位，用于管理员确认"填的是哪把钥匙"。"""
    if not value:
        return ""
    if len(value) <= 8:
        return MASK
    return f"{value[:4]}{MASK}{value[-4:]}"


class SecretBox:
    """用数据目录里的主密钥做对称加密。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fernet: Fernet | None = None

    def _cipher(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet

        if self.path.is_file():
            raw = self.path.read_bytes().strip()
            if not raw:
                raise SecretError(f"主密钥文件 {self.path} 是空的")
        else:
            raw = Fernet.generate_key()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # 先写临时文件再改名，避免写到一半断电留下半把钥匙
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(raw)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                # Windows 上 chmod 基本无效，不阻断
                pass
            tmp.replace(self.path)

        try:
            self._fernet = Fernet(raw)
        except (ValueError, TypeError) as exc:
            raise SecretError(f"主密钥文件 {self.path} 格式不正确：{exc}") from None
        return self._fernet

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        token = self._cipher().encrypt(plaintext.encode("utf-8")).decode("ascii")
        return f"{PREFIX}{token}"

    def decrypt(self, stored: str) -> str:
        """解不开时返回空串而不是抛异常。

        主密钥丢失后整库的密钥都读不出来，这时最合理的表现是"AI 未配置"，
        让管理员重新填一次，而不是让每个请求都 500。
        """
        if not stored:
            return ""
        if not stored.startswith(PREFIX):
            # 不是本方案写的值。不认识就当作没有，避免把垃圾当密钥去调上游
            log.warning("密钥格式不认识，已忽略（前缀缺失）")
            return ""
        try:
            return self._cipher().decrypt(stored[len(PREFIX) :].encode("ascii")).decode("utf-8")
        except (InvalidToken, SecretError, ValueError) as exc:
            log.warning("密钥无法解密：%s", exc)
            return ""


__all__ = ["KEY_FILENAME", "MASK", "PREFIX", "SecretBox", "SecretError", "mask_secret"]
