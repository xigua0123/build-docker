"""jdbot 配置：读取项目根目录下 data/Config.yaml（容器内 /app/data/Config.yaml）。

采用 YAML 格式（原生支持 `#` 注释）；首次启动配置缺失时自动从 config.example.yaml 复制模板。
配置只来自 YAML 文件，不读取环境变量。仅保留 Telegram 渠道、青龙下发与 /ck 联动任务相关项。
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import yaml

from .security import split_list

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILENAME = "Config.yaml"
TEMPLATE_FILENAME = "config.example.yaml"

DEFAULTS: dict[str, Any] = {
    # ── Telegram Bot（长轮询 + 回复发送） ──
    "TG_BotToken": "",
    "TG_AllowedUsers": "",          # 入站白名单（数字用户 ID 或用户名，逗号分隔；仅显式匹配，无通配符）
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
CLAMP_KEYS: dict[str, tuple[int, int, int]] = {
    "TG_PollingTimeout": (1, 60, 10),
    "QL_Timeout": (2, 120, 15),
}
STR_KEYS = {
    "TG_BotToken", "TG_AllowedUsers", "TG_Proxy", "OutboundProxy",
    "WSKEY_JSKEY_KEYWORDS",
    "QL_URL", "QL_ClientID", "QL_ClientSecret", "QL_Token", "QL_Proxy",
    "QL_CKEnvName", "QL_WSCKEnvName",
    "CK_RunCronIDs", "CK_RunScript", "CK_RunScriptPath",
}


def data_dir() -> Path:
    """运行数据目录：项目根目录下的 data/（保存 Config.yaml 与 tg_offset.txt）。"""
    return BASE_DIR / "data"


def config_path() -> Path:
    """配置文件路径：数据目录下的 Config.yaml（即 data/Config.yaml）。"""
    return data_dir() / CONFIG_FILENAME


def ensure_config(path: str | Path | None = None) -> tuple[Path, bool]:
    """确保配置文件存在：缺失时自动从 config.example.yaml 复制模板（父目录自动创建）。

    返回 ``(配置文件路径, 是否新建)``。若目标已存在（哪怕误建成目录）则原样返回，由 ``Config`` 加载时报错。
    """
    target = Path(path) if path is not None else config_path()
    if target.exists():
        return target, False
    template = BASE_DIR / TEMPLATE_FILENAME
    if not template.is_file():
        raise ConfigError(f"缺少配置模板 {template}，无法自动生成 {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(template, target)
    return target, True


def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes", "on", "y"}


class ConfigError(ValueError):
    pass


class Config:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else config_path()
        self.unknown_keys: list[str] = []
        self._data: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        disk: dict[str, Any] = {}
        if self.path.exists() and self.path.is_dir():
            raise ConfigError(
                f"配置路径 {self.path} 是目录而不是文件；请删除该目录，"
                "并从 config.example.yaml 复制出 Config.yaml 文件"
            )
        if self.path.exists():
            try:
                loaded = yaml.safe_load(self.path.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                raise ConfigError(f"{self.path.name} 解析失败：{exc}") from exc
            if loaded is not None:
                if not isinstance(loaded, dict):
                    raise ConfigError(f"{self.path.name} 顶层必须是键值映射（key: value）")
                disk = loaded
        self.unknown_keys = sorted(str(k) for k in disk if k not in DEFAULTS)
        merged = copy.deepcopy(DEFAULTS)
        for k, v in disk.items():
            if k in DEFAULTS:
                merged[k] = v
        self._data = self._normalize(merged)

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
            v = data.get(k, default)
            if k in BOOL_KEYS:
                out[k] = default if v is None else _as_bool(v)
            else:
                out[k] = "" if v is None else v
        for k in STR_KEYS:
            out[k] = str(out.get(k) or "").strip()
        out["QL_URL"] = out["QL_URL"].rstrip("/")
        for k, (lo, hi, default) in CLAMP_KEYS.items():
            out[k] = self._clamp(out.get(k), lo, hi, default)
        return out

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    @staticmethod
    def validate(cfg: dict[str, Any]) -> list[str]:
        """启动前检查，返回缺失/错误项提示列表（空列表表示配置完整）。"""
        problems: list[str] = []
        if not str(cfg.get("TG_BotToken") or "").strip():
            problems.append("TG_BotToken 未配置")
        if not split_list(cfg.get("TG_AllowedUsers")):
            problems.append("TG_AllowedUsers 未配置（填 Telegram 数字用户 ID / 用户名，逗号分隔）")
        if cfg.get("QL_URL") and not str(cfg["QL_URL"]).startswith(("http://", "https://")):
            problems.append("QL_URL 需以 http:// 或 https:// 开头")
        if not cfg.get("QL_URL"):
            problems.append("QL_URL 未配置（如 http://192.168.10.240:5700）")
        if not (cfg.get("QL_Token") or (cfg.get("QL_ClientID") and cfg.get("QL_ClientSecret"))):
            problems.append("青龙凭据未配置（QL_Token 或 QL_ClientID + QL_ClientSecret）")
        ck_env = str(cfg.get("QL_CKEnvName") or "JD_COOKIE")
        wsk_env = str(cfg.get("QL_WSCKEnvName") or "JD_WSCK")
        if ck_env == wsk_env:
            problems.append("QL_CKEnvName 与 QL_WSCKEnvName 不能相同")
        return problems
