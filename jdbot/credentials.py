"""京东 CK / wskey / jskey 规则（与 ifox 同源）→ 青龙 JD_COOKIE / JD_WSCK 下发。

解析规则沿用 ifox-send / ifox 的 jd_common.py；差异（按需求调整）：
* wskey / jskey 统一写完整 ``pin=xxx;wskey=xxx;`` / ``pin=xxx;jskey=xxx;`` 文本；
* 已移除 AutoConvertWskey（GenToken 换 CK）能力；
* 已移除内置的“特价”关键字规则，wskey→jskey 关键字改写完全由配置文件
  ``WSKEY_JSKEY_KEYWORDS`` 控制（``|`` 分隔，留空则仅 ``jskey=`` 写法触发）。

沿用 ifox 的解析规则：
* 独立键名匹配（忽略 whwswswws / unionwsws / sdtoken / jmafinger 等噪声片段）；
* pt_key + pt_pin 就近配对，URL 编解码 pin，>=20 字符才算有效；
* wskey / jskey + pin 就近配对；出现 jskey= 或文本命中配置关键字时改写为
  ``pin=xxx;jskey=xxx;``；
* 支持 JSON 文本。
"""

from __future__ import annotations

import json
import re
from typing import Any

from .jd_common import (
    TOKEN_RE, build_ck, cookie_dict, decode_pin, extract_entries, extract_json_entries,
    format_wsck, normalize_ck, parse_jskey_keywords, parse_wsck_text,
)
from .qinglong import QingLongClient, QingLongError

# 日志脱敏正则：兼容普通 key=value / key: value 与 JSON 带引号形式（"pt_key":"..."）。
# 不复用 jd_common.TOKEN_RE（它不允许键名后出现引号，导致 JSON 凭据无法脱敏）。
MASK_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])(?P<pre>(?:pt_key|wskey|jskey)[ \t]*["']?[ \t]*[=:][ \t]*["']?)"""
    r"""(?P<v>[^;"'&,}\]\\{}\s:；，。、；）】》”’]+)""",
    re.IGNORECASE,
)


def mask_secret_text(text: Any) -> str:
    """日志脱敏：只隐藏 pt_key / wskey / jskey 值，保留 pin 便于排查。"""
    def _sub(m: re.Match[str]) -> str:
        v = str(m.group("v") or "")
        masked = (v[:4] + "..." + v[-4:]) if len(v) > 12 else "***"
        return f"{m.group('pre')}{masked}"

    return MASK_RE.sub(_sub, str(text or ""))


def detect_bare_tokens(text: str) -> list[dict[str, str]]:
    """检测未配对 pin 的 pt_key / wskey / jskey 令牌（用于按钮选择覆盖变量）。

    只返回键名与长度合规的令牌；whwswswws / unionwsws / sdtoken / guid 等噪声自动忽略。
    """
    text = str(text or "")
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, token: str, key_name: str = "") -> None:
        token = str(token or "").strip()
        if len(token) < 20:
            return
        key = (kind, token)
        if key in seen:
            return
        seen.add(key)
        out.append({"kind": kind, "token": token, "key_name": key_name or kind})

    for m in TOKEN_RE.finditer(text):
        k = m.group("k").lower()
        if k == "pt_key":
            add("ck", m.group("v"), "pt_key")
        elif k in {"wskey", "jskey"}:
            add("wskey", m.group("v"), k)

    # JSON 中带引号的键名（TOKEN_RE 不匹配 "pt_key":"..." 形式）
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        data = None
    if data is not None:
        for it in (data if isinstance(data, list) else [data]):
            if not isinstance(it, dict):
                continue
            if it.get("pin") or it.get("pt_pin") or it.get("ck"):
                continue
            if it.get("pt_key"):
                add("ck", str(it["pt_key"]), "pt_key")
            if it.get("jskey"):
                add("wskey", str(it["jskey"]), "jskey")
            elif it.get("wskey"):
                add("wskey", str(it["wskey"]), "wskey")
    return out


def build_replacement_value(env: dict[str, Any], kind: str, token: str,
                            keyword_hit: bool) -> tuple[str, str]:
    """按原变量保留 pin/pt_pin 与键名，仅替换 token 值；返回 (新值, pin)。

    * CK：保留原 pt_pin / pin（或备注），输出 ``pt_pin=..;pt_key=<token>;``；
    * wskey/jskey：保留原变量中的 pin/pt_pin（旧裸 token 变量取备注），
      未命中关键字时保留原 wskey/jskey 键名，命中关键字时写为 jskey。
    """
    value = str(env.get("value") or "")
    if kind == "ck":
        d = cookie_dict(value)
        pin = decode_pin(d.get("pt_pin") or d.get("pin") or str(env.get("remarks") or ""))
        if not pin:
            raise ValueError("该变量缺少 pin / pt_pin 信息，无法安全替换")
        return build_ck(token, pin), pin

    pin = ""
    orig_key = "wskey"
    for ent in extract_entries(value):
        if ent.get("kind") == "wskey" and ent.get("wskey"):
            pin = str(ent.get("pin") or "")
            orig_key = str(ent.get("key_name") or "wskey")
            break
    if not pin:
        d = cookie_dict(value)
        pin = decode_pin(d.get("pin") or d.get("pt_pin") or "")
    if not pin:
        pin = decode_pin(str(env.get("remarks") or ""))
    if not pin:
        raise ValueError("该变量缺少 pin / pt_pin 信息，无法安全替换")
    fmt = "jskey" if (keyword_hit or orig_key == "jskey") else "wskey"
    return format_wsck(pin, token, fmt), pin


def jskey_keywords_from_cfg(cfg: Any) -> list[str]:
    """读取配置项 ``WSKEY_JSKEY_KEYWORDS`` 并解析为关键字词列表。

    ``|``（兼容全角 ``｜``）分隔，去空白/空项/大小写不敏感去重；未配置或留空返回 ``[]``
    （不按关键字触发改写，仅保留 ``jskey=`` 写法识别）。
    """
    return parse_jskey_keywords(cfg.get("WSKEY_JSKEY_KEYWORDS"))


_FULL_WSCK_RE = re.compile(r"(?i)^(?:pin|pt_pin|wskey|jskey|pt_key)\s*=")


def _normalize_wskey_entry(ent: dict[str, Any], keyword_hit: bool) -> dict[str, Any] | None:
    """规范化 wskey 条目：按需改写为 jskey，并始终由 pin + 纯 token 重建 wsck。

    * ``keyword_hit`` 为真或原条目 key_name 为 jskey 时，输出 ``pin=xxx;jskey=xxx;``；
    * 否则输出 ``pin=xxx;wskey=xxx;``；
    * 若 token 本身是完整文本（例如 JSON 中给的 ``pin=..;wskey=..;``），先提取纯 token
      再重拼，避免出现 ``pin=xxx;jskey=pin=xxx;...`` 这类前缀重复；
    * 含分隔符但无法解析出合法 token（或 token < 20 字符）时返回 None，由调用方丢弃。
    """
    pin = str(ent.get("pin") or "")
    token = str(ent.get("wskey") or "").strip()
    key_name = str(ent.get("key_name") or "wskey").lower()
    if ";" in token or _FULL_WSCK_RE.match(token):
        clean_token, embedded_name = parse_wsck_text(token)
        if not clean_token or clean_token == token or ";" in clean_token:
            return None
        token = clean_token
        if embedded_name == "jskey":
            key_name = "jskey"
    if len(token) < 20:
        return None
    fmt = "jskey" if (keyword_hit or key_name == "jskey") else "wskey"
    return {**ent, "wskey": token, "key_name": fmt, "wsck": format_wsck(pin, token, fmt)}


def parse_credentials(text: str, keywords: list[str] | str | None = None) -> list[dict[str, Any]]:
    """从任意文本/JSON 中提取 CK、wskey、jskey 条目，按 (类型, pin) 去重。

    ``keywords`` 为触发 wskey → jskey 改写的关键字词（来自配置 ``WSKEY_JSKEY_KEYWORDS``，
    可为 ``|`` 分隔字符串或列表；``None``/空 = 不按关键字触发，仅 ``jskey=`` 写法触发）。

    改写规则：文本命中任一关键字词（子串、忽略大小写）或条目本身取自 ``jskey=`` 时，
    统一输出 ``pin=xxx;jskey=xxx;``；否则保持 ``pin=xxx;wskey=xxx;``。同一 (类型, pin)
    只保留一条（重复时优先保留 jskey 条目），输出值始终由 pin + 纯 token 重拼，
    不会重复叠加 ``pin=...;jskey=...;`` 前缀。
    """
    text = str(text or "")
    kws = parse_jskey_keywords(keywords)
    text_low = text.lower()
    keyword_hit = any(kw.lower() in text_low for kw in kws) if kws else False
    entries = extract_json_entries(text) + extract_entries(text, keywords=kws)
    out: list[dict[str, Any]] = []
    index: dict[tuple[str, str], int] = {}
    for ent in entries:
        if ent.get("kind") == "wskey":
            normalized = _normalize_wskey_entry(ent, keyword_hit)
            if normalized is None:
                continue
            ent = normalized
        key = (str(ent.get("kind")), str(ent.get("pin")))
        if key in index:
            prev = index[key]
            # 同一 pin 先出现 wskey、后出现 jskey 时保留 jskey
            if ent.get("key_name") == "jskey" and out[prev].get("key_name") != "jskey":
                out[prev] = ent
            continue
        index[key] = len(out)
        out.append(ent)
    return out


def _match_env_by_pin(envs: list[dict[str, Any]], pin: str, *, ck_env: bool,
                      legacy_token: str = "") -> dict[str, Any] | None:
    pin_text = str(pin or "").strip()
    pin_norm = pin_text.lstrip("@").lower()
    for env in envs:
        remarks = str(env.get("remarks") or "").strip()
        if remarks and (remarks == pin_text or remarks.lstrip("@").lower() == pin_norm):
            return env
        value = str(env.get("value") or "")
        if ck_env:
            norm = normalize_ck(value)
            if norm and decode_pin(cookie_dict(norm).get("pt_pin", "")).lstrip("@").lower() == pin_norm:
                return env
        else:
            # 兼容旧数据：历史 JD_WSCK 只存裸 token（无 pin 前缀），按 token 相等认定为同一凭据
            if legacy_token and value.strip() == legacy_token:
                return env
            for ent in extract_entries(value):
                if ent.get("kind") == "wskey" and str(ent.get("pin") or "").strip().lstrip("@").lower() == pin_norm:
                    return env
    return None


async def _upsert(ql: QingLongClient, name: str, pin: str, value: str,
                  envs: list[dict[str, Any]], *, ck_env: bool,
                  legacy_token: str = "") -> str:
    existing = _match_env_by_pin(envs, pin, ck_env=ck_env, legacy_token=legacy_token)
    if existing:
        # 只覆盖值：不提交 remarks / labels / status，原有备注与标签保持不变
        await ql.update_env(existing.get("id"), name, value)
        # 若原变量处于禁用状态（status != 0），用独立 enable 接口重新启用，仍不动备注与标签
        if str(existing.get("status") or 0) != "0":
            try:
                await ql.enable_envs([existing.get("id")])
            except QingLongError as exc:
                raise QingLongError(f"值已更新，但启用失败：{exc}") from exc
        envs = [e for e in envs if e.get("id") != existing.get("id")]
        envs.append({**existing, "value": value, "status": 0})
        return "更新"
    created = await ql.create_env(name, value, pin)
    env_id = created.get("id") if isinstance(created, dict) else None
    entry = {"name": name, "value": value, "remarks": pin}
    if env_id is not None:
        entry["id"] = env_id
    envs.append(entry)
    return "新增"


async def ingest_to_qinglong(cfg: Any, text: str, *,
                             entries: list[dict[str, Any]] | None = None,
                             client: QingLongClient | None = None) -> dict[str, Any]:
    """把文本中的 CK / wskey / jskey 条目按 ifox 解析规则写入青龙环境变量。

    wskey / jskey 统一写完整 ``pin=xxx;wskey=xxx;`` 文本。
    ``entries`` / ``client`` 可由调用方传入，避免重复解析与重复建连接；未传入时自建并负责关闭。
    """
    parsed = list(entries) if entries is not None else parse_credentials(
        text, keywords=jskey_keywords_from_cfg(cfg))
    summary: dict[str, Any] = {"empty": not parsed, "items": [], "failed": []}
    if not parsed:
        return summary
    ql = client or QingLongClient(cfg)
    own = client is None
    try:
        if not ql.configured:
            return {**summary, "failed": [{"pin": "", "msg": "青龙未配置"}]}
        ck_name = str(cfg.get("QL_CKEnvName") or "JD_COOKIE")
        wsk_name = str(cfg.get("QL_WSCKEnvName") or "JD_WSCK")
        kinds = {str(ent.get("kind")) for ent in parsed}
        ck_envs = await ql.list_envs(ck_name) if "ck" in kinds else []
        wsk_envs = await ql.list_envs(wsk_name) if "wskey" in kinds else []
        for ent in parsed:
            kind = ent.get("kind")
            pin = str(ent.get("pin") or "")
            try:
                if kind == "ck":
                    verb = await _upsert(ql, ck_name, pin, str(ent["ck"]), ck_envs, ck_env=True)
                    summary["items"].append({"kind": "ck", "pin": pin, "ok": True,
                                             "msg": f"{verb} {ck_name}（CK）"})
                elif kind == "wskey":
                    key_name = str(ent.get("key_name") or "wskey")
                    # 用户要求：wskey / jskey 统一写完整 pin=..;wskey=..; / pin=..;jskey=..; 文本
                    verb = await _upsert(ql, wsk_name, pin, str(ent["wsck"]), wsk_envs,
                                         ck_env=False, legacy_token=str(ent.get("wskey") or ""))
                    summary["items"].append({"kind": "wskey", "pin": pin, "ok": True,
                                             "msg": f"{verb} {wsk_name}（{key_name}）"})
                else:
                    summary["failed"].append({"pin": pin, "msg": "未知条目类型"})
            except QingLongError as exc:
                summary["failed"].append({"pin": pin, "msg": str(exc)})
                summary["items"].append({"kind": kind, "pin": pin, "ok": False, "msg": str(exc)})
        return summary
    finally:
        if own:
            await ql.aclose()


def summarize_ingest(summary: dict[str, Any]) -> str:
    if summary.get("empty"):
        return ""
    lines = ["青龙凭据处理完成："]
    for it in summary.get("items", []):
        lines.append(f"- {it.get('pin') or '-'}：{it.get('msg')}")
    if summary.get("failed"):
        lines.append(f"失败 {len(summary['failed'])} 条")
    return "\n".join(lines)[:3500]
