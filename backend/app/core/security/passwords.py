"""密码哈希与校验。"""

from pwdlib import PasswordHash
from pwdlib.exceptions import HashVerificationError, UnknownHashError

_PASSWORD_HASHER = PasswordHash.recommended()
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128


def hash_password(password: str) -> str:
    """使用推荐的 Argon2id 算法生成密码哈希。"""
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError("密码长度必须在 12 到 128 个字符之间")
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """校验密码；遇到无法识别或格式错误的哈希时返回失败。"""
    try:
        return _PASSWORD_HASHER.verify(password, password_hash)
    except (HashVerificationError, UnknownHashError):
        return False
