"""Telegram Bot：长轮询接收消息 + Bot API 回复发送（单渠道）。

* 失败退避：网络异常 / API 返回 ok:false（401、409、429 等）按指数退避重试，429 遵循 retry_after；
* 启动检查：getMe 校验 token 与代理，deleteWebhook 清理 webhook，避免 getUpdates 409；
* offset 持久化：每条 update 处理完成后原子写盘（at-least-once，不丢消息）；
* 连接复用：单个 httpx.AsyncClient，按请求覆盖超时。
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .credentials import mask_secret_text
from .http import new_client

log = logging.getLogger("jdbot.telegram")
API = "https://api.telegram.org"


class TelegramError(Exception):
    """Telegram API 调用失败；retry_after 来自 429 响应。"""

    def __init__(self, message: str, *, status: int | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


@dataclass
class InboundMessage:
    user_id: str
    chat_id: str
    text: str
    sender_name: str = ""
    username: str = ""
    chat_type: str = ""
    message_thread_id: str = ""


@dataclass
class CallbackQuery:
    id: str
    data: str
    user_id: str
    username: str
    chat_id: str
    message_id: str
    message_thread_id: str = ""


class TelegramBot:
    def __init__(self, cfg: Config, offset_file: str | Path):
        self.cfg = cfg
        self.offset_file = Path(offset_file)
        self.running = False
        self._client: Any = None

    @property
    def proxy(self) -> str:
        return str(self.cfg.get("TG_Proxy") or self.cfg.get("OutboundProxy") or "").strip()

    @property
    def poll_timeout(self) -> int:
        try:
            return int(self.cfg.get("TG_PollingTimeout") or 10)
        except (TypeError, ValueError):
            return 10

    def _http(self) -> Any:
        if self._client is None:
            self._client = new_client(self.proxy, self.poll_timeout + 5)
        return self._client

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass

    # ── offset 持久化（原子写） ──
    def _load_offset(self) -> int:
        try:
            return max(0, int(self.offset_file.read_text(encoding="utf-8").strip() or 0))
        except FileNotFoundError:
            return 0
        except (OSError, ValueError) as exc:
            log.warning("读取 tg offset 失败，按 0 处理：%s", exc)
            return 0

    def _save_offset(self, offset: int) -> None:
        tmp = self.offset_file.with_name(self.offset_file.name + ".tmp")
        try:
            self.offset_file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(str(int(offset)), encoding="utf-8")
            os.replace(tmp, self.offset_file)
        except OSError as exc:
            log.warning("保存 tg offset 失败：%s", exc)

    # ── Bot API ──
    async def api(self, method: str, payload: dict[str, Any] | None = None,
                  *, timeout: float | None = None) -> dict[str, Any]:
        token = str(self.cfg.get("TG_BotToken") or "").strip()
        if not token:
            raise TelegramError("TG_BotToken 未配置")
        try:
            resp = await self._http().post(
                f"{API}/bot{token}/{method}",
                json=payload or {},
                timeout=timeout if timeout is not None else self.poll_timeout + 5,
            )
        except Exception as exc:  # noqa: BLE001
            raise TelegramError(f"Telegram {method} 网络异常：{exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise TelegramError(
                f"Telegram {method} 返回非 JSON（HTTP {resp.status_code}）", status=resp.status_code
            ) from exc
        if not isinstance(data, dict) or not data.get("ok"):
            desc = ""
            retry_after: float | None = None
            if isinstance(data, dict):
                desc = str(data.get("description") or "")
                params = data.get("parameters")
                if isinstance(params, dict) and params.get("retry_after") is not None:
                    try:
                        retry_after = float(params["retry_after"])
                    except (TypeError, ValueError):
                        retry_after = None
            raise TelegramError(
                f"Telegram {method} 失败（HTTP {resp.status_code}）：{desc or str(data)[:160]}",
                status=resp.status_code, retry_after=retry_after,
            )
        return data

    async def check_connection(self) -> tuple[bool, str]:
        """启动检查：getMe 校验 token/代理，并清理 webhook 避免 getUpdates 409。"""
        try:
            me = await self.api("getMe", timeout=20.0)
        except TelegramError as exc:
            return False, str(exc)
        result = me.get("result") if isinstance(me.get("result"), dict) else {}
        username = str(result.get("username") or "").strip()
        who = f"@{username}" if username else str(result.get("id") or "bot")
        try:
            await self.api("deleteWebhook", {"drop_pending_updates": False}, timeout=20.0)
        except TelegramError as exc:
            log.warning("deleteWebhook 失败（若该 bot 已设置 webhook，getUpdates 会返回 409）：%s", exc)
        return True, who

    # ── 轮询 ──
    @staticmethod
    def _today_start() -> int:
        """当天 00:00:00（本地时区）的 Unix 时间戳。"""
        now = datetime.now()
        return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())

    async def poll(self, on_message: Any, on_callback: Any = None) -> None:
        """公开入口：维护 running 状态并执行长轮询循环。"""
        self.running = True
        try:
            await self._poll(on_message, on_callback)
        finally:
            self.running = False

    async def _poll(self, on_message: Any, on_callback: Any = None) -> None:
        offset = self._load_offset()
        backoff = 2.0
        while self.running:
            try:
                data = await self.api("getUpdates", {
                    "offset": offset,
                    "timeout": self.poll_timeout,
                    "allowed_updates": ["message", "callback_query"],
                })
            except asyncio.CancelledError:
                raise
            except TelegramError as exc:
                if exc.status in (401, 404):
                    wait = 60.0
                    log.error("%s；token 可能无效，%.0f 秒后重试", exc, wait)
                    backoff = 2.0
                elif exc.status == 409:
                    wait = 60.0
                    log.error("%s；请确认没有其它实例或 webhook 占用该 bot，%.0f 秒后重试", exc, wait)
                    backoff = 2.0
                elif exc.retry_after:
                    wait = max(1.0, exc.retry_after)
                    log.warning("%s；遵守 retry_after，%.0f 秒后重试", exc, wait)
                    backoff = 2.0
                else:
                    wait = backoff
                    backoff = min(max(backoff * 2, 2.0), 60.0)
                    log.warning("%s；%.0f 秒后重试", exc, wait)
                await asyncio.sleep(wait)
                continue

            backoff = 2.0
            updates = data.get("result") or []
            if not isinstance(updates, list):
                updates = []
            only_today = bool(self.cfg.get("TG_OnlyToday"))
            cutoff = self._today_start() if only_today else 0
            for upd in updates:
                if not isinstance(upd, dict):
                    continue
                uid = upd.get("update_id")
                try:
                    new_offset = int(uid) + 1
                except (TypeError, ValueError):
                    log.warning("跳过 update_id 非法的更新：%r", uid)
                    continue
                try:
                    msg = upd.get("message")
                    msg = msg if isinstance(msg, dict) else {}
                    raw_date = msg.get("date")
                    try:
                        msg_date = int(raw_date or 0)
                    except (TypeError, ValueError):
                        msg_date = 0
                    cb_raw = upd.get("callback_query")
                    if isinstance(cb_raw, dict) and cb_raw.get("data") and on_callback is not None:
                        cb_from = cb_raw.get("from")
                        cb_from = cb_from if isinstance(cb_from, dict) else {}
                        cb_msg = cb_raw.get("message")
                        cb_msg = cb_msg if isinstance(cb_msg, dict) else {}
                        cb_chat = cb_msg.get("chat")
                        cb_chat = cb_chat if isinstance(cb_chat, dict) else {}
                        cb = CallbackQuery(
                            id=str(cb_raw.get("id") or ""),
                            data=str(cb_raw.get("data") or ""),
                            user_id=str(cb_from.get("id") or ""),
                            username=str(cb_from.get("username") or ""),
                            chat_id=str(cb_chat.get("id") or ""),
                            message_id=str(cb_msg.get("message_id") or ""),
                            message_thread_id=str(cb_msg.get("message_thread_id") or ""),
                        )
                        try:
                            await on_callback(cb)
                        except asyncio.CancelledError:
                            raise
                        except Exception:  # noqa: BLE001
                            log.exception("处理按钮回调异常（该消息不再重试）")
                        offset = new_offset
                        self._save_offset(offset)
                        continue
                    text = str(msg.get("text") or "").strip()
                    if not text:
                        pass  # 非文本消息：仅推进 offset
                    elif cutoff and msg_date and msg_date < cutoff:
                        log.info("跳过积压旧消息（%s < 当天 00:00）：%s",
                                 datetime.fromtimestamp(msg_date).strftime("%m-%d %H:%M"),
                                 mask_secret_text(text)[:80])
                    else:
                        fro = msg.get("from")
                        fro = fro if isinstance(fro, dict) else {}
                        chat = msg.get("chat")
                        chat = chat if isinstance(chat, dict) else {}
                        inbound = InboundMessage(
                            user_id=str(fro.get("id") or ""),
                            chat_id=str(chat.get("id") or ""),
                            text=text,
                            sender_name=str(fro.get("username") or fro.get("first_name") or ""),
                            username=str(fro.get("username") or ""),
                            chat_type=str(chat.get("type") or ""),
                            message_thread_id=str(msg.get("message_thread_id") or ""),
                        )
                        try:
                            await on_message(inbound)
                        except asyncio.CancelledError:
                            raise
                        except Exception:  # noqa: BLE001
                            # 处理层已捕获常规异常；这里兜底避免单条消息杀死轮询进程
                            log.exception("处理入站消息异常（该消息不再重试）")
                except Exception:  # noqa: BLE001
                    log.exception("解析 Telegram update 失败，跳过（update_id=%r）", uid)
                offset = new_offset
                self._save_offset(offset)

    async def send(self, text: str, *, chat_id: str, message_thread_id: str = "",
                   reply_markup: dict[str, Any] | None = None) -> bool:
        cid = str(chat_id or "").strip()
        if not cid:
            log.warning("Telegram 发送失败：缺少 chat_id")
            return False
        body = str(text or "").strip()[:4000]
        if not body and reply_markup is None:
            return True
        payload: dict[str, Any] = {"chat_id": cid, "text": body,
                                   "disable_web_page_preview": True}
        tid = str(message_thread_id or "").strip()
        if tid.isdecimal() and int(tid) > 0:
            payload["message_thread_id"] = int(tid)
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            await self.api("sendMessage", payload, timeout=20.0)
            return True
        except TelegramError as exc:
            log.warning("Telegram 回复失败：%s", exc)
            return False

    async def edit_message_text(self, chat_id: str, message_id: str, text: str) -> bool:
        if not chat_id or not message_id:
            return False
        try:
            await self.api("editMessageText", {
                "chat_id": chat_id, "message_id": message_id,
                "text": str(text or "").strip()[:4000],
                "disable_web_page_preview": True,
            }, timeout=20.0)
            return True
        except TelegramError as exc:
            log.warning("Telegram 编辑消息失败：%s", exc)
            return False

    async def answer_callback_query(self, callback_id: str, text: str = "") -> bool:
        if not callback_id:
            return False
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = str(text)[:200]
            payload["show_alert"] = False
        try:
            await self.api("answerCallbackQuery", payload, timeout=20.0)
            return True
        except TelegramError as exc:
            log.warning("Telegram 回调应答失败：%s", exc)
            return False
