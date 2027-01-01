"""Telegram Bot：长轮询接收消息 + Bot API 回复发送（与 ifox-send 同源，精简为单渠道）。

支持按消息时间戳过滤：TG_OnlyToday 开启时只处理当天（运行机器本地时区 00:00 起）
的消息，离线期间积压的旧消息会被跳过（offset 照常推进，不会重复拉取）。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .http import new_client
from .security import split_list

log = logging.getLogger("jdbot.telegram")
API = "https://api.telegram.org"


@dataclass
class InboundMessage:
    user_id: str
    chat_id: str
    text: str
    msgid: str = ""
    sender_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class TelegramBot:
    def __init__(self, cfg: Config, offset_file: str | Path):
        self.cfg = cfg
        self.offset_file = Path(offset_file)
        self.running = False
        self.last_error = ""

    @property
    def proxy(self) -> str:
        return str(self.cfg.get("TG_Proxy") or self.cfg.get("OutboundProxy") or "").strip()

    def _load_offset(self) -> int:
        try:
            return int(self.offset_file.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return 0

    def _save_offset(self, offset: int) -> None:
        try:
            self.offset_file.parent.mkdir(parents=True, exist_ok=True)
            self.offset_file.write_text(str(offset), encoding="utf-8")
        except OSError as exc:
            log.warning("保存 tg offset 失败：%s", exc)

    async def api(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
        token = str(self.cfg.get("TG_BotToken") or "").strip()
        if not token:
            return None
        try:
            async with new_client(self.proxy, float(self.cfg.get("TG_PollingTimeout") or 10) + 5) as client:
                resp = await client.post(f"{API}/bot{token}/{method}", json=payload or {})
                data = resp.json()
            if not data.get("ok"):
                self.last_error = f"Telegram {method} 失败：{str(data)[:160]}"
                log.warning(self.last_error)
                return None
            return data
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"Telegram {method} 异常：{exc}"
            log.warning(self.last_error)
            return None

    @staticmethod
    def _today_start() -> int:
        """当天 00:00:00（本地时区）的 Unix 时间戳。"""
        now = datetime.now()
        return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())

    async def _poll(self, on_message: Any) -> None:
        offset = self._load_offset()
        while self.running:
            try:
                data = await self.api("getUpdates", {
                    "offset": offset,
                    "timeout": int(self.cfg.get("TG_PollingTimeout") or 10),
                    "allowed_updates": ["message"],
                })
                updates = (data or {}).get("result") or []
                only_today = bool(self.cfg.get("TG_OnlyToday"))
                cutoff = self._today_start() if only_today else 0
                for upd in updates:
                    uid = upd.get("update_id")
                    if uid is not None:
                        offset = int(uid) + 1
                        self._save_offset(offset)
                    msg = upd.get("message") or {}
                    text = str(msg.get("text") or "").strip()
                    if not text:
                        continue
                    msg_date = int(msg.get("date") or 0)
                    if cutoff and msg_date and msg_date < cutoff:
                        log.info("跳过积压旧消息（%s < 当天 00:00）：%s",
                                 datetime.fromtimestamp(msg_date).strftime("%m-%d %H:%M"),
                                 text[:80])
                        continue
                    fro = msg.get("from") or {}
                    chat = msg.get("chat") or {}
                    inbound = InboundMessage(
                        user_id=str(fro.get("id") or ""),
                        chat_id=str(chat.get("id") or ""),
                        text=text,
                        msgid=str(uid or ""),
                        sender_name=str(fro.get("username") or fro.get("first_name") or ""),
                    )
                    await on_message(inbound)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"Telegram 轮询异常：{exc}"
                log.warning(self.last_error)
                await asyncio.sleep(2)

    async def send(self, text: str, *, chat_id: str = "") -> bool:
        if not chat_id:
            pool = split_list(self.cfg.get("TG_AllowedUsers"))
            chat_id = next((x for x in pool if x.lstrip("-").isdigit()), "")
        if not chat_id:
            self.last_error = "Telegram 无可用 chat_id（请填写 TG_AllowedUsers）"
            log.warning(self.last_error)
            return False
        res = await self.api("sendMessage", {"chat_id": chat_id,
                                             "text": str(text or "").strip()[:4000],
                                             "disable_web_page_preview": True})
        return bool(res)
