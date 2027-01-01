"""jdbot 配置：config.yaml（可用环境变量 JDBOT_CONFIG 指定路径）。

仅保留 Telegram 渠道、青龙下发与 /ck 联动任务相关项。
"""

from __future__ import annotations

import copy
import os
import threading
from pathlib import Path
from typing import Any

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
MASK = "******"

SENSITIVE_KEYS = {"QL_ClientSecret", "QL_Token", "TG_BotToken"}

DEFAULTS: dict[str, Any] = {
    # ── Telegram Bot（长轮询 + 回复发送） ──
    "TG_BotToken": "",
    "TG_AllowedUsers": "",      # 入站白名单（用户 ID 或用户名，逗号分隔）；@all / * 允许所有人
    "TG_PollingTimeout": 10,
    "TG_OnlyToday": True,       # 只处理当天（本地时区 00:00 起）的消息，跳过离线期间积压的旧消息
    "TG_Proxy": "",             # 访问 Telegram API 的代理；留空沿用 OutboundProxy
    # 出站代理：Telegram 等需要访问境外接口时使用
    "OutboundProxy": "",
    # 青龙面板
    "QL_URL": "",               # 如 http://192.168.10.240:5700
    "QL_ClientID": "",
    "QL_ClientSecret": "",
    "QL_Token": "",             # 静态 token，与 client_id/secret 二选一
    "QL_Proxy": "",
    "QL_Timeout": 15,
    "QL_CKEnvName": "JD_COOKIE",
    "QL_WSCKEnvName": "JD_WSCK",
    # /ck 成功入库后联动运行（可只配一项或都不配）
    "CK_RunCronIDs": "",        # 要运行的青龙定时任务 ID，逗号分隔，如 "1,2"
    "CK_RunScript": "",         # 要运行的青龙脚本文件名，如 "jd_ck.js"
    "CK_RunScriptPath": "",     # 脚本所在目录（可选，默认青龙 scripts 根目录）
}

BOOL_KEYS = {"TG_OnlyToday"}
INT_KEYS = {"QL_Timeout", "TG_PollingTimeout"}

ENV_OVERRIDES = {
    "TG_BotToken": "JDBOT_TG_BOT_TOKEN",
    "QL_URL": "JDBOT_QL_URL",
    "QL_ClientID": "JDBOT_QL_CLIENT_ID",
    "QL_ClientSecret": "JDBOT_QL_CLIENT_SECRET",
    "QL_Token": "JDBOT_QL_TOKEN",
}


def config_path() -> Path:
    p = os.environ.get("JDBOT_CONFIG")
    return Path(p) if p else BASE_DIR / "config.yaml"


def _as_bool(v: Any) -> bool:
    return str(v).strip().lower() in {"1", "true", "yes", "on", "y"}


class ConfigError(ValueError):
    pass


class Config:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else config_path()
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self.reload()

    def reload(self) -> dict[str, Any]:
        with self._lock:
            disk: dict[str, Any] = {}
            if self.path.exists():
                try:
                    loaded = yaml.safe_load(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        disk = loaded
                except yaml.YAMLError as exc:
                    raise ConfigError(f"config.yaml 解析失败：{exc}") from exc
            merged = {**copy.deepcopy(DEFAULTS), **disk}
            for key, env in ENV_OVERRIDES.items():
                val = os.environ.get(env, "").strip()
                if val:
                    merged[key] = val
            self._data = self._normalize(merged)
            return copy.deepcopy(self._data)

    def _normalize(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in data.items():
            if k in BOOL_KEYS:
                out[k] = _as_bool(v)
            elif k in INT_KEYS:
                try:
                    out[k] = int(v)
                except (TypeError, ValueError):
                    out[k] = DEFAULTS.get(k)
            else:
                out[k] = "" if v is None else v
        for k, v in DEFAULTS.items():
            out.setdefault(k, copy.deepcopy(v))
        out["TG_BotToken"] = str(out.get("TG_BotToken") or "").strip()
        out["TG_AllowedUsers"] = str(out.get("TG_AllowedUsers") or "").strip()
        out["TG_PollingTimeout"] = max(1, min(60, int(out.get("TG_PollingTimeout") or 10)))
        out["QL_URL"] = str(out.get("QL_URL") or "").strip().rstrip("/")
        out["QL_Timeout"] = max(2, min(120, int(out.get("QL_Timeout") or 15)))
        return out

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def masked(self) -> dict[str, Any]:
        data = self.as_dict()
        for key in SENSITIVE_KEYS:
            if data.get(key):
                data[key] = MASK
        return data

    @staticmethod
    def validate(cfg: dict[str, Any]) -> list[str]:
        """启动前检查，返回缺失项提示列表（空列表表示配置完整）。"""
        problems: list[str] = []
        if not str(cfg.get("TG_BotToken") or "").strip():
            problems.append("TG_BotToken 未配置")
        if cfg.get("QL_URL") and not str(cfg["QL_URL"]).startswith(("http://", "https://")):
            problems.append("QL_URL 需以 http:// 或 https:// 开头")
        if not cfg.get("QL_URL"):
            problems.append("QL_URL 未配置（如 http://192.168.10.240:5700）")
        if not (cfg.get("QL_Token") or (cfg.get("QL_ClientID") and cfg.get("QL_ClientSecret"))):
            problems.append("青龙凭据未配置（QL_Token 或 QL_ClientID + QL_ClientSecret）")
        return problems
