"""通用常量与解析：UA、Cookie/wskey 解析与拼装、设备指纹、脱敏。"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from typing import Any
from urllib.parse import quote, unquote

UA_PC = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_M = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)
UA_WECHAT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.49(0x1800312c) NetType/WIFI Language/zh_CN"
)
UA_APP = "JD4iPhone/12.2.0 (iPhone; iOS 17.5; Scale/3.00)"

APPID_JD = "jd-cphdeveloper-m"
CLIENT_VERSION = "13.2.6"

# 令牌正则（键值对，值不含分隔符）。
# 仅在“独立键名”处匹配（左侧不能是字母/数字/下划线/短横线），避免把 whwswswws= / unionwsws= /
# sdtoken= / jmafinger 之类的无关片段误当成 pin / wskey；jskey 为 JD_WSCK 的另一种写法，与 wskey 等价。
# 值中排除中英文标点与空白/冒号/花括号，避免把后面的噪声片段一起吞进值里。
TOKEN_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])(?P<k>pt_key|pt_pin|wskey|jskey|pin)\s*[=:]\s*["']?"""
    r"""(?P<v>[^;"'&,}\]\\{}\s:；，。、；）】》”’]+)""",
    re.IGNORECASE,
)


def now_ms() -> int:
    return int(time.time() * 1000)


def decode_pin(pin: str) -> str:
    return unquote(str(pin or "")).strip()


def encode_pin(pin: str) -> str:
    return quote(decode_pin(pin), safe="")


def cookie_dict(ck: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in str(ck or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            if k:
                out[k] = v.strip()
    return out


def build_ck(pt_key: str, pin: str) -> str:
    """由 pt_key 与明文 pin 拼装标准京东 CK（pt_pin 做 URL 编码）。"""
    return f"pt_key={pt_key.strip()};pt_pin={encode_pin(pin)};"


def normalize_ck(ck: str) -> str:
    """把任意顺序/带空格的 CK 归一化为 ``pt_key=..;pt_pin=..;``；失败返回空串。"""
    d = cookie_dict(ck)
    pt_key = d.get("pt_key", "").strip()
    pt_pin = d.get("pt_pin", "").strip()
    if not pt_key or not pt_pin:
        return ""
    return build_ck(pt_key, decode_pin(pt_pin))


def mask_ck(ck: str) -> str:
    """脱敏展示：保留 pt_pin，pt_key 仅保留前后各 6 位。"""
    d = cookie_dict(ck)
    key = d.get("pt_key", "")
    pin = d.get("pt_pin", "")
    if not key and not pin:
        return ""
    masked = key if len(key) <= 14 else f"{key[:6]}...{key[-6:]}"
    return f"pt_key={masked};pt_pin={pin};"


def _pair_tokens(tokens: list[tuple[str, str, int]],
                 key_names: set[str], pin_names: set[str]) -> list[tuple[str, str, str]]:
    """把 key 与 pin 按位置就近配对（每条记录内 key 与 pin 相邻）；返回 (键名, key 值, pin)。"""
    keys = [(k, v, pos) for k, v, pos in tokens if k in key_names]
    pins = [(v, pos) for k, v, pos in tokens if k in pin_names]
    used: set[int] = set()
    used_keys: set[int] = set()
    pairs: list[tuple[str, str, str]] = []
    for ki, (kname, key, kpos) in enumerate(keys):
        best_i, best_d = -1, None
        for i, (pin, ppos) in enumerate(pins):
            if i in used:
                continue
            d = abs(ppos - kpos)
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        if best_i >= 0 and best_d is not None and best_d <= 240:
            used.add(best_i)
            used_keys.add(ki)
            pairs.append((kname, key, pins[best_i][0]))
    # 兜底：仅剩一个 key 与一个 pin 未配对时（中间夹了超长噪声片段），直接配对
    left_keys = [(i, k) for i, k in enumerate(keys) if i not in used_keys]
    left_pins = [(i, p) for i, p in enumerate(pins) if i not in used]
    if len(left_keys) == 1 and len(left_pins) == 1:
        kname, key, _ = left_keys[0][1]
        pairs.append((kname, key, left_pins[0][1][0]))
    return pairs


def parse_wsck_text(value: str, default_pin: str = "") -> tuple[str, str]:
    """解析存储的 wsck 值，返回 (token, key_name)。

    兼容三种形态：纯 token（key_name=wskey）；``pin=..;wskey=..;``；``pin=..;jskey=..;``。
    """
    raw = str(value or "").strip()
    if not raw:
        return "", "wskey"
    if "=" in raw or ";" in raw:
        for ent in extract_entries(raw):
            if ent.get("kind") == "wskey" and ent.get("wskey"):
                return str(ent["wskey"]), str(ent.get("key_name") or "wskey")
    return raw, "wskey"


def format_wsck(pin: str, token: str, key_name: str = "wskey") -> str:
    """拼装入库/环境变量文本：``pin=xxx;wskey=xxx;`` 或 ``pin=xxx;jskey=xxx;``。"""
    name = "jskey" if str(key_name).lower() == "jskey" else "wskey"
    return f"pin={decode_pin(pin)};{name}={str(token).strip()};"


def parse_jskey_keywords(value: Any = None) -> list[str]:
    """解析触发 wskey → jskey 改写的关键字词配置（全部来自配置，无内置关键字）。

    * ``None`` / 空字符串 / 空列表：返回 ``[]``（关闭关键字触发，仅保留 ``jskey=`` 写法识别）；
    * 字符串：按 ``|``（兼容全角 ``｜``）分隔；
    * 列表/元组等可迭代对象：逐项处理；
    * 去首尾空白、丢弃空项、大小写不敏感去重（保序）。
    """
    if value is None:
        raw_parts: list[str] = []
    elif isinstance(value, str):
        raw_parts = [value]
    else:
        try:
            raw_parts = [str(x) for x in value]
        except TypeError:
            raw_parts = [str(value)]
    out: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        for kw in re.split(r"[|｜]", part):
            kw = kw.strip()
            if not kw:
                continue
            low = kw.lower()
            if low in seen:
                continue
            seen.add(low)
            out.append(kw)
    return out


def extract_entries(text: str, keywords: Any = None) -> list[dict[str, Any]]:
    """从任意文本中提取 CK / wskey 条目（自动忽略 whwswswws/unionwsws/sdtoken 等无关片段）。

    返回列表元素形如::

        {"kind": "ck", "pin": "jd_xxx", "pt_key": "AAJ...", "ck": "pt_key=..;pt_pin=..;"}
        {"kind": "wskey", "pin": "jd_xxx", "wskey": "AAJ...", "key_name": "wskey",
         "wsck": "pin=jd_xxx;wskey=AAJ...;"}

    规则：``jskey=`` 写法，或文本包含任一关键字词（``keywords``，由配置提供，字符串按 ``|``
    分隔；子串匹配、忽略大小写）时，截取到的 wskey 统一改写为
    ``pin=xxx;jskey=xxx;`` 格式（``key_name="jskey"``，``wsck`` 为改写后的文本）；
    其余情况下 ``pin=xxx;wskey=xxx;``（``key_name="wskey"``）。
    """
    text = str(text or "")
    kws = parse_jskey_keywords(keywords)
    text_low = text.lower()
    special = any(kw.lower() in text_low for kw in kws) if kws else False
    tokens: list[tuple[str, str, int]] = []
    for m in TOKEN_RE.finditer(text):
        k = m.group("k").lower()
        v = m.group("v").strip()
        if not v:
            continue
        tokens.append((k, v, m.start()))
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    # CK：pt_key + pt_pin
    for _kname, pt_key, pin in _pair_tokens(tokens, {"pt_key"}, {"pt_pin"}):
        if len(pt_key) < 20:
            continue
        pin_dec = decode_pin(pin)
        if not pin_dec or (pt_key, pin_dec) in seen:
            continue
        seen.add((pt_key, pin_dec))
        entries.append({"kind": "ck", "pin": pin_dec, "pt_key": pt_key, "ck": build_ck(pt_key, pin_dec)})

    # wskey：wskey / jskey + pin/pt_pin（JD_WSCK 两种写法：pin=..;wskey=..; 与 pin=..;jskey=..;）
    for key_name, wskey, pin in _pair_tokens(tokens, {"wskey", "jskey"}, {"pin", "pt_pin"}):
        if len(wskey) < 20:
            continue
        pin_dec = decode_pin(pin)
        if not pin_dec or (wskey, pin_dec) in seen:
            continue
        seen.add((wskey, pin_dec))
        fmt = "jskey" if (special or key_name == "jskey") else "wskey"
        entries.append({
            "kind": "wskey", "pin": pin_dec, "wskey": wskey,
            "key_name": fmt, "wsck": format_wsck(pin_dec, wskey, fmt),
        })
    return entries


def extract_json_entries(text: str) -> list[dict[str, Any]]:
    """兼容 JSON 文本（[{"pin":..,"wskey":..}] 或 {"pt_key":..,"pt_pin":..}）。"""
    import json

    text = str(text or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    items = data if isinstance(data, list) else [data]
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        if it.get("pt_key") and (it.get("pt_pin") or it.get("pin")):
            pin = decode_pin(str(it.get("pt_pin") or it.get("pin")))
            out.append({"kind": "ck", "pin": pin, "pt_key": str(it["pt_key"]), "ck": build_ck(str(it["pt_key"]), pin)})
        elif (it.get("wskey") or it.get("jskey")) and (it.get("pin") or it.get("pt_pin")):
            pin = decode_pin(str(it.get("pin") or it.get("pt_pin")))
            fmt = "jskey" if it.get("jskey") and not it.get("wskey") else "wskey"
            token = str(it.get("wskey") or it.get("jskey"))
            out.append({"kind": "wskey", "pin": pin, "wskey": token, "key_name": fmt,
                        "wsck": format_wsck(pin, token, fmt)})
        elif it.get("ck") and (it.get("pin") or it.get("pt_pin")):
            pin = decode_pin(str(it.get("pin") or it.get("pt_pin")))
            nck = normalize_ck(str(it["ck"]))
            if nck:
                out.append({"kind": "ck", "pin": pin, "pt_key": cookie_dict(nck)["pt_key"], "ck": nck})
    return out


def gen_fp(pin: str) -> str:
    """按账号生成稳定的 32 位设备指纹。"""
    return hashlib.sha256(f"ifox::device::{decode_pin(pin)}".encode("utf-8")).hexdigest()[:32]


def gen_uuid() -> str:
    return secrets.token_hex(16)


def mobile_headers(pin: str = "", ua: str = UA_M) -> dict[str, str]:
    h = {
        "User-Agent": ua,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Origin": "https://home.m.jd.com",
        "Referer": "https://home.m.jd.com/",
    }
    if pin:
        h["Referer"] = f"https://home.m.jd.com/myJd/home.action?pin={encode_pin(pin)}"
    return h
