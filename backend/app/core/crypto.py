"""凭据加密工具。

QQ 机器人的 AppSecret 属于高敏凭据：一旦落库就必须是密文，
接口回显只能给脱敏值。这里用 AES-GCM（认证加密，带完整性校验）。

存储格式：``enc:v1:<base64url(nonce || ciphertext || tag)>``
带前缀是为了兼容早期的明文数据 —— 读到没有前缀的值就原样返回，
这样老库不需要停服迁移，下次写入时自动升级成密文。
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings

_PREFIX = "enc:v1:"
_AAD = b"ypt/credential/v1"
_NONCE_LEN = 12
_KEY_LEN = 32


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _load_key() -> bytes:
    """取出 32 字节主密钥。

    优先用 CREDENTIAL_ENCRYPTION_KEY（推荐生产环境显式配置，便于单独轮换）；
    没配就从 SECRET_KEY 用 HKDF 派生，保证本地开发开箱能跑。
    """
    configured = (settings.CREDENTIAL_ENCRYPTION_KEY or "").strip()
    if configured:
        key = _b64d(configured)
        if len(key) != _KEY_LEN:
            raise ValueError(
                "CREDENTIAL_ENCRYPTION_KEY 必须是 base64 编码的 32 字节密钥，"
                f"当前解出 {len(key)} 字节"
            )
        return key

    return HKDF(
        algorithm=hashes.SHA256(),
        length=_KEY_LEN,
        salt=b"ypt-credential-salt",
        info=b"bot-secret-encryption",
    ).derive(settings.SECRET_KEY.encode())


def generate_key() -> str:
    """生成一个可直接写进 .env 的主密钥。"""
    return _b64e(os.urandom(_KEY_LEN))


def encrypt_secret(plain: str) -> str:
    """加密敏感字符串；空值原样返回，避免污染可空字段。"""
    if not plain:
        return ""
    if is_encrypted(plain):
        return plain
    nonce = os.urandom(_NONCE_LEN)
    ciphertext = AESGCM(_load_key()).encrypt(nonce, plain.encode(), _AAD)
    return _PREFIX + _b64e(nonce + ciphertext)


def decrypt_secret(stored: str) -> str:
    """解密；遇到旧的明文数据直接返回，保证向后兼容。"""
    if not stored:
        return ""
    if not is_encrypted(stored):
        return stored
    blob = _b64d(stored[len(_PREFIX):])
    nonce, ciphertext = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
    return AESGCM(_load_key()).decrypt(nonce, ciphertext, _AAD).decode()


def is_encrypted(value: str) -> bool:
    return bool(value) and value.startswith(_PREFIX)


def mask_secret(plain_or_stored: str, keep: int = 4) -> str:
    """脱敏回显：``a1b2****9z8y``。给前端展示用，永远不返回明文。"""
    if not plain_or_stored:
        return ""
    try:
        plain = decrypt_secret(plain_or_stored)
    except Exception:
        # 解不开（密钥轮换过）也不能把密文吐给前端
        return "**" * 4
    if len(plain) <= keep * 2:
        return plain[:2] + "*" * 6
    return f"{plain[:keep]}{'*' * 8}{plain[-keep:]}"
