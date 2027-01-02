"""jdbot 配置：config.json（可用环境变量 JDBOT_CONFIG 指定路径）。

配置支持带注释的 JSON（JSONC）：`//` 行注释与 `/* ... */` 块注释会在解析前安全去除，
字符串内部的 `//`（如 URL）不受影响。

仅保留 Telegram 渠道、青龙下发与 /ck 联动任务相关项。
"""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    # ── Telegram Bot（长轮询 + 回复发送） ──
    "TG_BotToken": "",
    "TG_AllowedUsers": "",          # 入站白名单（数字用户 ID 或用户名，逗号分隔）；@all / * 允许所有人
    "TG_ReplyUnauthorized": False,  # 白名单外用户发消息时是否回复“无权访问”（默认静默）
    "TG_PollingTimeout": 10,
    "TG_OnlyToday": True,           # 只处理当天（本地时区 00:00 起）的消息，跳过离线期间积压的旧消息
    "TG_Proxy": "",                 # 访问 Telegram API 的代理；留空沿用 OutboundProxy
    # 出站代理：Telegram 等需要访问境外接口时使用
    "OutboundProxy": "",
    # wskey → jskey 改写关键字（| 分隔，如 "特价|促销|优惠"；留空 = 仅 jskey= 写法触发）
    "WSKEY_JSKEY_KEYWORDS": "",
    # 青龙面板
    "QL_URL": "",                   # 如 http://192.168.10.240:5700
    "QL_ClientID": "",
    "QL_ClientSecret": "",
    "QL_Token": "",                 # 静态 token，与 client_id/secret 二选一
    "QL_Proxy": "",
    "QL_Timeout": 15,
    "QL_CKEnvName": "JD_COOKIE",
    "QL_WSCKEnvName": "JD_WSCK",
    # /ck 成功入库后联动运行（可只配一项或都不配）
    "CK_RunCronIDs": "",            # 要运行的青龙定时任务 ID，逗号分隔，如 "1,2"
    "CK_RunScript": "",             # 要运行的青龙脚本文件名，如 "jd_ck.js"
    "CK_RunScriptPath": "",         # 脚本所在目录（可选，默认青龙 scripts 根目录）
}

BOOL_KEYS = {"TG_OnlyToday", "TG_ReplyUnauthorized"}
INT_KEYS = {"QL_Timeout", "TG_PollingTimeout"}
STR_KEYS = {
    "TG_BotToken", "TG_AllowedUsers", "TG_Proxy", "OutboundProxy",
    "WSKEY_JSKEY_KEYWORDS",
    "QL_URL", "QL_ClientID", "QL_ClientSecret", "QL_Token", "QL_Proxy",
    "QL_CKEnvName", "QL_WSCKEnvName",
    "CK_RunCronIDs", "CK_RunScript", "CK_RunScriptPath",
}

ENV_OVERRIDES = {
    "TG_BotToken": "JDBOT_TG_BOT_TOKEN",
    "TG_AllowedUsers": "JDBOT_TG_ALLOWED_USERS",
    "QL_URL": "JDBOT_QL_URL",
    "QL_ClientID": "JDBOT_QL_CLIENT_ID",
    "QL_ClientSecret": "JDBOT_QL_CLIENT_SECRET",
    "QL_Token": "JDBOT_QL_TOKEN",
}


def strip_json_comments(text: str) -> str:
    """去除 JSONC 中的 `//` 行注释与 `/* ... */` 块注释（保留字符串内的内容与转义）。"""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(i + 2, n)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def config_path() -> Path:
    p = os.environ.get("JDBOT_CONFIG")
    return Path(p) if p else BASE_DIR / "config.json"


def data_dir() -> Path:
    """运行数据目录（轮询 offset 等）；可用 JDBOT_DATA_DIR 覆盖。"""
    p = os.environ.get("JDBOT_DATA_DIR")
    return Path(p) if p else BASE_DIR / "data"


def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes", "on", "y"}


class ConfigError(ValueError):
    pass


class Config:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else config_path()
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self.unknown_keys: list[str] = []
        self.reload()

    def reload(self) -> dict[str, Any]:
        with self._lock:
            disk: dict[str, Any] = {}
            if self.path.exists():
                try:
                    raw = self.path.read_text(encoding="utf-8")
                    loaded = json.loads(strip_json_comments(raw))
                except json.JSONDecodeError as exc:
                    raise ConfigError(f"config.json 解析失败：{exc}") from exc
                if loaded is not None and not isinstance(loaded, dict):
                    raise ConfigError("config.json 顶层必须是 JSON 对象")
                if isinstance(loaded, dict):
                    disk = loaded
            self.unknown_keys = sorted(str(k) for k in disk if k not in DEFAULTS)
            merged = copy.deepcopy(DEFAULTS)
            for k, v in disk.items():
                if k in DEFAULTS:
                    merged[k] = v
            for key, env in ENV_OVERRIDES.items():
                val = os.environ.get(env, "").strip()
                if val:
                    merged[key] = val
            self._data = self._normalize(merged)
            return copy.deepcopy(self._data)

    @staticmethod
    def _clamp(value: Any, lo: int, hi: int, default: int) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            n = default
        return max(lo, min(hi, n))

    def _normalize(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, default in DEFAULTS.items():
            v = data.get(k, copy.deepcopy(default))
            if k in BOOL_KEYS:
                out[k] = copy.deepcopy(default) if v is None else _as_bool(v)
            elif k in INT_KEYS:
                try:
                    out[k] = int(v)
                except (TypeError, ValueError):
                    out[k] = int(default)
            else:
                out[k] = "" if v is None else v
        for k in STR_KEYS:
            out[k] = str(out.get(k) or "").strip()
        out["QL_URL"] = out["QL_URL"].rstrip("/")
        out["TG_PollingTimeout"] = self._clamp(out.get("TG_PollingTimeout"), 1, 60, 10)
        out["QL_Timeout"] = self._clamp(out.get("QL_Timeout"), 2, 120, 15)
        return out

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    @staticmethod
    def validate(cfg: dict[str, Any]) -> list[str]:
        """启动前检查，返回缺失/错误项提示列表（空列表表示配置完整）。"""
        problems: list[str] = []
        if not str(cfg.get("TG_BotToken") or "").strip():
            problems.append("TG_BotToken 未配置")
        if not str(cfg.get("TG_AllowedUsers") or "").strip():
            problems.append("TG_AllowedUsers 未配置（填 Telegram 数字用户 ID / 用户名，或 @all）")
        if cfg.get("QL_URL") and not str(cfg["QL_URL"]).startswith(("http://", "https://")):
            problems.append("QL_URL 需以 http:// 或 https:// 开头")
        if not cfg.get("QL_URL"):
            problems.append("QL_URL 未配置（如 http://192.168.10.240:5700）")
        if not (cfg.get("QL_Token") or (cfg.get("QL_ClientID") and cfg.get("QL_ClientSecret"))):
            problems.append("青龙凭据未配置（QL_Token 或 QL_ClientID + QL_ClientSecret）")
        return problems
