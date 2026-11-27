"""幂等键格式校验与规范化 JSON 请求摘要计算。"""

import hashlib
import json
import re
from typing import Any

from app.core.exceptions import ApiError, ErrorCode

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "Idempotency-Replayed"
_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{16,128}$")


def validate_idempotency_key(raw_key: str | None) -> str:
    """校验 Idempotency-Key 存在、长度 16 至 128 且字符合法，拒绝时不回显键值。"""
    if raw_key is None or not _IDEMPOTENCY_KEY_RE.fullmatch(raw_key):
        raise ApiError(
            "Idempotency-Key 缺失或格式无效，必须为 16 至 128 位字母、数字或 . _ - :",
            code=ErrorCode.INVALID_REQUEST,
            status_code=400,
        )
    return raw_key


def compute_canonical_request_hash(payload: Any) -> str:
    """对语义相同的 JSON 数据执行键排序规范化并计算 SHA-256 摘要。"""
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
