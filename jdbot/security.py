"""入站白名单判定（与 ifox-send 同源）。"""

from __future__ import annotations


def split_list(value: object) -> list[str]:
    text = str(value or "").replace("，", ",").replace("；", ",").replace(";", ",")
    out: list[str] = []
    for part in text.replace("\r", ",").replace("\n", ",").split(","):
        for tok in part.split():
            tok = tok.strip()
            if tok and tok not in out:
                out.append(tok)
    return out


def sender_allowed(sender: str, global_allow: object, channel_allow: object = "") -> bool:
    """白名单：频道级留空则沿用全局；@all / * 表示允许所有人；普通用户名 all 不误判。"""
    allow = split_list(channel_allow) or split_list(global_allow)
    if not allow:
        return False
    if any(x in {"@all", "*"} for x in allow):
        return True
    sender = str(sender or "").strip()
    return bool(sender) and sender in allow
