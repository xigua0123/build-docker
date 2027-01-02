"""入站白名单判定（支持 Telegram 数字用户 ID 与用户名，仅显式匹配，无通配符）。"""

from __future__ import annotations

from collections.abc import Iterable


def split_list(value: object) -> list[str]:
    text = str(value or "").replace("，", ",").replace("；", ",").replace(";", ",")
    out: list[str] = []
    for part in text.replace("\r", ",").replace("\n", ",").split(","):
        for tok in part.split():
            tok = tok.strip()
            if tok and tok not in out:
                out.append(tok)
    return out


def _norm(value: object) -> str:
    """规范化白名单项/发送者标识：去首尾空白、去前导 @、忽略大小写。"""
    return str(value or "").strip().lstrip("@").lower()


def senders_allowed(senders: Iterable[object], allow: object) -> bool:
    """白名单判定：仅按显式列出的数字用户 ID / 用户名匹配，不支持任何通配符。

    * 数字 Telegram 用户 ID 精确匹配，用户名忽略大小写与前导 ``@``；
    * 空白名单 = 拒绝所有人（fail-closed）。
    """
    allowed = split_list(allow)
    if not allowed:
        return False
    normalized = [_norm(s) for s in senders if str(s or "").strip()]
    if not normalized:
        return False
    allowed_norm = {_norm(x) for x in allowed}
    return any(s in allowed_norm for s in normalized)
