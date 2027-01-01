"""京东 CK / wskey / jskey 规则（与 ifox 同源）→ 青龙 JD_COOKIE / JD_WSCK 下发。

解析规则与 ifox-send / ifox 的 jd_common.py 完全一致；下发差异（按用户要求调整）：
* wskey / jskey 统一写完整 ``pin=xxx;wskey=xxx;`` / ``pin=xxx;jskey=xxx;`` 文本；
* 已移除 AutoConvertWskey（GenToken 换 CK）能力。

沿用 ifox 的解析规则：
* 独立键名匹配（忽略 whwswswws / unionwsws / sdtoken / jmafinger 等噪声片段）；
* pt_key + pt_pin 就近配对，URL 编解码 pin，>=20 字符才算有效；
* wskey / jskey + pin 就近配对；出现“特价”或 jskey= 时改写为 ``pin=xxx;jskey=xxx;``；
* 支持 JSON 文本。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .jd_common import (
    cookie_dict, decode_pin, extract_entries, extract_json_entries, normalize_ck,
)
from .qinglong import QingLongClient, QingLongError

log = logging.getLogger("jdbot.credentials")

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


def parse_credentials(text: str) -> list[dict[str, Any]]:
    """从任意文本/JSON 中提取 CK、wskey、jskey 条目，按 (类型, pin) 去重。"""
    entries = extract_json_entries(text) + extract_entries(text)
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for ent in entries:
        key = (str(ent.get("kind")), str(ent.get("pin")))
        if key in seen:
            continue
        seen.add(key)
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
            if norm and decode_pin(cookie_dict(norm).get("pt_pin", "")) == pin_text:
                return env
        else:
            # 兼容旧数据：历史 JD_WSCK 只存裸 token（无 pin 前缀），按 token 相等认定为同一凭据
            if legacy_token and value.strip() == legacy_token:
                return env
            for ent in extract_entries(value):
                if ent.get("pin") == pin_text and ent.get("kind") == "wskey":
                    return env
    return None


async def _upsert(ql: QingLongClient, name: str, pin: str, value: str,
                  envs: list[dict[str, Any]], *, ck_env: bool,
                  legacy_token: str = "") -> str:
    existing = _match_env_by_pin(envs, pin, ck_env=ck_env, legacy_token=legacy_token)
    if existing:
        # 用户发送新凭据视为修复/启用：status 置 0，避免旧变量处于禁用状态时“更新成功但不生效”
        await ql.update_env(existing.get("id"), name, value, pin, 0)
        envs = [e for e in envs if e.get("id") != existing.get("id")]
        envs.append({**existing, "value": value, "remarks": pin, "status": 0})
        return "更新"
    await ql.create_env(name, value, pin)
    envs.append({"name": name, "value": value, "remarks": pin})
    return "新增"


async def ingest_to_qinglong(cfg: Any, text: str, *, source: str = "bot",
                             entries: list[dict[str, Any]] | None = None,
                             client: QingLongClient | None = None) -> dict[str, Any]:
    """把文本中的 CK / wskey / jskey 条目按 ifox 解析规则写入青龙环境变量。

    wskey / jskey 统一写完整 ``pin=xxx;wskey=xxx;`` 文本。
    ``entries`` / ``client`` 可由调用方传入，避免重复解析与重复建连接；未传入时自建并负责关闭。
    """
    parsed = list(entries) if entries is not None else parse_credentials(text)
    summary: dict[str, Any] = {"empty": not parsed, "items": [], "ck": [], "wskey": [],
                               "failed": []}
    if not parsed:
        return summary
    ql = client or QingLongClient(cfg)
    own = client is None
    try:
        if not ql.configured:
            return {**summary, "failed": [{"pin": "", "msg": "青龙未配置"}]}
        ck_name = str(cfg.get("QL_CKEnvName") or "JD_COOKIE")
        wsk_name = str(cfg.get("QL_WSCKEnvName") or "JD_WSCK")
        ck_envs = await ql.list_envs(ck_name)
        wsk_envs = await ql.list_envs(wsk_name)
        for ent in parsed:
            kind = ent.get("kind")
            pin = str(ent.get("pin") or "")
            try:
                if kind == "ck":
                    verb = await _upsert(ql, ck_name, pin, str(ent["ck"]), ck_envs, ck_env=True)
                    summary["ck"].append(pin)
                    summary["items"].append({"kind": "ck", "pin": pin, "ok": True,
                                             "msg": f"{verb} {ck_name}（CK）"})
                elif kind == "wskey":
                    key_name = str(ent.get("key_name") or "wskey")
                    # 用户要求：wskey / jskey 统一写完整 pin=..;wskey=..; / pin=..;jskey=..; 文本
                    verb = await _upsert(ql, wsk_name, pin, str(ent["wsck"]), wsk_envs,
                                         ck_env=False, legacy_token=str(ent.get("wskey") or ""))
                    summary["wskey"].append(pin)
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
