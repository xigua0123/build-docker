"""入站白名单判定（与 ifox-send 同源，支持数字用户 ID 与用户名）。"""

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


def senders_allowed(senders: Iterable[object], global_allow: object,
                    channel_allow: object = "") -> bool:
    """白名单判定。

    * 频道级留空则沿用全局；``@all`` / ``*`` 表示允许所有人；普通用户名 ``all`` 不误判；
    * 数字 Telegram 用户 ID 精确匹配，用户名忽略大小写与前导 ``@``；
    * 空白名单 = 拒绝所有人（fail-closed）。
    """
    allow = split_list(channel_allow) or split_list(global_allow)
    if not allow:
        return False
    normalized = [_norm(s) for s in senders if str(s or "").strip()]
    if not normalized:
        return False
    if any(x in {"@all", "*"} for x in allow):
        return True
    allowed = {_norm(x) for x in allow}
    return any(s in allowed for s in normalized)


def sender_allowed(sender: str, global_allow: object, channel_allow: object = "") -> bool:
    """单标识白名单判定（向后兼容）。"""
    return senders_allowed([sender], global_allow, channel_allow)
