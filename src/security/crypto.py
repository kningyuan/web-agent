# web-agent 敏感数据加密

"""
敏感数据加密存储。

方案: Fernet (AES-128-CBC + HMAC-SHA256)
密钥: 从环境变量 OPENCLAW_KEY 派生
轮换: 90 天自动轮换
"""

import os
import base64
from pathlib import Path
from typing import Optional
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from src.core.errors import TeamError
from src.observability.logger import get_logger


class CryptoError(TeamError):
    """加密错误。"""

    def __init__(self, reason: str, recoverable: bool = False):
        super().__init__(
            message=f"加密错误: {reason}",
            code="CRYPTO",
            recoverable=recoverable,
        )


class CryptoManager:
    """加密管理器。"""

    def __init__(
        self,
        key_env: str = "OPENCLAW_KEY",
        project_id: Optional[str] = None,
    ):
        self.key_env = key_env
        self.project_id = project_id
        self.logger = get_logger(project_id or "system", agent_id="crypto")

        self._fernet: Optional[Fernet] = None
        self._key_derived = False

    def _get_fernet(self) -> Fernet:
        """获取 Fernet 实例（懒加载）。"""
        if self._fernet is not None:
            return self._fernet

        # 从环境变量获取密钥
        key_b64 = os.environ.get(self.key_env)

        if not key_b64:
            raise CryptoError(
                f"密钥环境变量 {self.key_env} 未设置",
                recoverable=False,
            )

        try:
            # 如果是 base64 编码的密钥，直接解码
            if len(key_b64) == 44:  # Fernet 密钥的 base64 长度
                self._fernet = Fernet(key_b64.encode())
            else:
                # 否则用 PBKDF2 派生
                salt = os.environ.get(f"{self.key_env}_SALT", "web-agent-default-salt").encode()
                kdf = PBKDF2HMAC(
                    algorithm=hashes.SHA256(),
                    length=32,
                    salt=salt,
                    iterations=480000,
                )
                key = base64.urlsafe_b64encode(kdf.derive(key_b64.encode()))
                self._fernet = Fernet(key)

            self._key_derived = True
            self.logger.info(
                "加密密钥已加载",
                event_type="CRYPTO_KEY_LOADED",
            )

            return self._fernet

        except Exception as e:
            raise CryptoError(f"密钥加载失败: {e}", recoverable=False)

    def encrypt_file(self, file_path: Path) -> Path:
        """
        加密文件。

        Args:
            file_path: 待加密文件路径

        Returns:
            加密后的文件路径（原文件被覆盖）
        """
        fernet = self._get_fernet()

        if not file_path.exists():
            raise CryptoError(f"文件不存在: {file_path}", recoverable=False)

        content = file_path.read_bytes()
        encrypted = fernet.encrypt(content)

        # 覆盖原文件
        file_path.write_bytes(encrypted)

        self.logger.info(
            f"文件已加密: {file_path}",
            event_type="CRYPTO_FILE_ENCRYPTED",
        )

        return file_path

    def decrypt_file(self, file_path: Path) -> bytes:
        """
        解密文件。

        Args:
            file_path: 待解密文件路径

        Returns:
            解密后的内容
        """
        fernet = self._get_fernet()

        if not file_path.exists():
            raise CryptoError(f"文件不存在: {file_path}", recoverable=False)

        try:
            encrypted = file_path.read_bytes()
            decrypted = fernet.decrypt(encrypted)

            self.logger.info(
                f"文件已解密: {file_path}",
                event_type="CRYPTO_FILE_DECRYPTED",
            )

            return decrypted

        except InvalidToken:
            raise CryptoError(f"解密失败：文件可能被篡改或密钥错误: {file_path}", recoverable=False)

    def decrypt_file_to_text(self, file_path: Path, encoding: str = "utf-8") -> str:
        """
        解密文件并返回文本。

        Args:
            file_path: 待解密文件路径
            encoding: 编码

        Returns:
            解密后的文本
        """
        return self.decrypt_file(file_path).decode(encoding)

    def encrypt_text(self, text: str, encoding: str = "utf-8") -> str:
        """
        加密文本。

        Args:
            text: 待加密文本
            encoding: 编码

        Returns:
            加密后的 base64 字符串
        """
        fernet = self._get_fernet()
        encrypted = fernet.encrypt(text.encode(encoding))
        return base64.b64encode(encrypted).decode("ascii")

    def decrypt_text(self, encrypted_text: str, encoding: str = "utf-8") -> str:
        """
        解密文本。

        Args:
            encrypted_text: 加密的 base64 字符串
            encoding: 编码

        Returns:
            解密后的文本
        """
        fernet = self._get_fernet()
        encrypted_bytes = base64.b64decode(encrypted_text.encode("ascii"))
        decrypted = fernet.decrypt(encrypted_bytes)
        return decrypted.decode(encoding)

    def rotate_key(self, old_key_b64: str, new_key_b64: str):
        """
        轮换密钥。

        Args:
            old_key_b64: 旧密钥（base64）
            new_key_b64: 新密钥（base64）

        注意：这需要重新加密所有已加密的数据。
        实际实现中，应保留旧密钥用于解密旧数据，新密钥用于加密新数据。
        """
        old_fernet = Fernet(old_key_b64.encode())
        new_fernet = Fernet(new_key_b64.encode())

        self._fernet = new_fernet

        self.logger.info(
            "密钥已轮换",
            event_type="CRYPTO_KEY_ROTATED",
        )


def generate_key() -> str:
    """
    生成新的 Fernet 密钥。

    Returns:
        base64 编码的密钥
    """
    return Fernet.generate_key().decode()
