"""入站消息处理：白名单、凭据入库、/cron 置顶任务按钮、无 pin 凭据选择覆盖。

回复策略（仅三类）：
* 入库成功汇总「青龙凭据处理完成：...」；
* 青龙接口失败 / 按钮失效的简短错误；
* 白名单外用户提示（仅 TG_ReplyUnauthorized=true 时）。
其余闲聊、无法识别的凭据一律静默。
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any

from .credentials import (
    build_replacement_value, detect_bare_tokens, env_pin_from_value, ingest_to_qinglong,
    jskey_keywords_from_cfg, mask_secret_text, parse_credentials, summarize_ingest,
)
from .qinglong import QingLongClient, QingLongError
from .security import senders_allowed
from .telegram import CallbackQuery, InboundMessage

log = logging.getLogger("jdbot.bot")

UNAUTHORIZED_TEXT = "无权访问：请联系管理员把你的 ID 加入 TG_AllowedUsers。"
QL_NOT_CONFIGURED_TEXT = (
    "青龙面板尚未配置：请在 data/Config.yaml 填写 QL_URL 及 "
    "QL_ClientID/QL_ClientSecret（或 QL_Token）。"
)
PENDING_TTL = 600  # 无 pin 凭据按钮有效期（秒）


@dataclass
class _Pending:
    kind: str
    token: str
    keyword_hit: bool
    user_id: str
    created_at: float


def _button_text(text: str, limit: int = 64) -> str:
    """Telegram 内联按钮文字上限 64 字符。"""
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def parse_command(text: str) -> tuple[str, str]:
    """只识别 ``/cron``；其余消息返回 (``plain``, 原文)。支持 @机器人 前缀/后缀。"""
    raw = str(text or "").strip()
    if not raw:
        return "", ""
    if raw.startswith("@"):
        parts = raw.split(None, 1)
        raw = parts[1].strip() if len(parts) > 1 else ""
        if not raw:
            return "", ""
    parts = raw.split(None, 1)
    head = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    cmd = head[1:] if head.startswith("/") else head
    cmd = cmd.split("@", 1)[0]
    if cmd == "cron":
        return "cron", rest
    return "plain", raw


class BotHandler:
    def __init__(self, cfg: Any, bot: Any):
        self.cfg = cfg
        self._bot = bot
        self._pending: dict[str, _Pending] = {}
        self._batches: dict[str, list[str]] = {}  # batch_id -> 该消息关联的 nonce 列表

    def allowed(self, msg: InboundMessage | CallbackQuery) -> bool:
        return senders_allowed([msg.user_id, msg.username], self.cfg.get("TG_AllowedUsers"))

    def _prune_pending(self) -> None:
        now = time.time()
        for nonce, p in list(self._pending.items()):
            if now - p.created_at > PENDING_TTL:
                self._pending.pop(nonce, None)
        valid = set(self._pending)
        for bid, nonces in list(self._batches.items()):
            if not any(n in valid for n in nonces):
                self._batches.pop(bid, None)

    def _invalidate_batch_of(self, nonce: str) -> None:
        """使同一条消息上的所有变量按钮失效，避免重复选择。"""
        for bid, nonces in list(self._batches.items()):
            if nonce in nonces:
                self._batches.pop(bid, None)
                for n in nonces:
                    self._pending.pop(n, None)

    async def _error_reply(self, chat_id: str, thread_id: str, text: str) -> None:
        await self._bot.send(text, chat_id=chat_id, message_thread_id=thread_id)

    async def handle(self, msg: InboundMessage) -> None:
        self._prune_pending()
        if not self.allowed(msg):
            log.warning("拒绝白名单外用户 %s（id=%s）：%s",
                        msg.sender_name or msg.username or "-", msg.user_id,
                        mask_secret_text(msg.text)[:500])
            if self.cfg.get("TG_ReplyUnauthorized"):
                await self._bot.send(UNAUTHORIZED_TEXT, chat_id=msg.chat_id,
                                     message_thread_id=msg.message_thread_id)
            return
        action, _arg = parse_command(msg.text)
        log.info("收到消息 user=%s action=%s content=%s", msg.user_id, action,
                 mask_secret_text(msg.text)[:500])
        try:
            if action == "cron":
                await self._handle_cron(msg)
            else:
                await self._handle_message(msg)
        except QingLongError as exc:
            await self._error_reply(msg.chat_id, msg.message_thread_id, f"青龙执行失败：{exc}")
        except Exception as exc:  # noqa: BLE001
            log.exception("处理入站消息异常")
            await self._error_reply(msg.chat_id, msg.message_thread_id, f"处理失败：{exc}")

    async def _handle_message(self, msg: InboundMessage) -> None:
        kws = jskey_keywords_from_cfg(self.cfg)
        creds = parse_credentials(msg.text, keywords=kws)
        bare = [] if creds else detect_bare_tokens(msg.text)
        if not creds and not bare:
            return  # 闲聊、无法识别的文本：静默

        ql = QingLongClient(self.cfg)
        try:
            if not ql.configured:
                await self._error_reply(msg.chat_id, msg.message_thread_id, QL_NOT_CONFIGURED_TEXT)
                return
            if creds:
                summary = await ingest_to_qinglong(self.cfg, msg.text, entries=creds, client=ql)
                reply = summarize_ingest(summary)
                if reply:
                    await self._bot.send(reply, chat_id=msg.chat_id,
                                         message_thread_id=msg.message_thread_id)
                return
            await self._show_pick_buttons(ql, msg, bare, kws)
        finally:
            await ql.aclose()

    async def _handle_cron(self, msg: InboundMessage) -> None:
        ql = QingLongClient(self.cfg)
        try:
            if not ql.configured:
                await self._error_reply(msg.chat_id, msg.message_thread_id, QL_NOT_CONFIGURED_TEXT)
                return
            crons = await ql.list_crons()
            pinned = [c for c in crons
                      if str(c.get("id") or "").isdecimal()
                      and (int(c.get("isPinned") or 0) == 1 or c.get("isPinned") is True)]
            if not pinned:
                await self._error_reply(msg.chat_id, msg.message_thread_id, "青龙没有置顶任务")
                return
            rows = [[{"text": _button_text(c.get("name") or f"任务 {c.get('id')}"),
                      "callback_data": f"cron:{int(c['id'])}"}] for c in pinned]
            rows.append([{"text": "取消", "callback_data": "cron:cancel"}])
            await self._bot.send("选择要运行的青龙置顶任务：", chat_id=msg.chat_id,
                                 message_thread_id=msg.message_thread_id,
                                 reply_markup={"inline_keyboard": rows})
        finally:
            await ql.aclose()

    async def _show_pick_buttons(self, ql: QingLongClient, msg: InboundMessage,
                                 bare: list[dict[str, str]], kws: list[str]) -> None:
        """无 pin 凭据：列出对应青龙变量按钮，点击后仅替换 token 值。"""
        text_low = msg.text.lower()
        keyword_hit = any(kw.lower() in text_low for kw in kws) if kws else False
        ck_name = str(self.cfg.get("QL_CKEnvName") or "JD_COOKIE")
        wsk_name = str(self.cfg.get("QL_WSCKEnvName") or "JD_WSCK")
        by_kind: dict[str, list[str]] = {"ck": [], "wskey": []}
        for item in bare:
            if item["kind"] in by_kind and item["token"] not in by_kind[item["kind"]]:
                by_kind[item["kind"]].append(item["token"])

        sections: list[str] = []
        buttons: list[dict[str, str]] = []
        nonce_map: dict[tuple[str, str], str] = {}

        for kind, var_name in (("ck", ck_name), ("wskey", wsk_name)):
            tokens = by_kind[kind]
            if not tokens:
                continue
            envs = await ql.list_envs(var_name)
            # 只列出能分辨的变量：有备注，或变量值里含 pin / pt_pin
            candidates = [e for e in envs if e.get("id") is not None
                          and (str(e.get("remarks") or "").strip()
                               or env_pin_from_value(e))]
            if not candidates:
                sections.append(f"青龙没有可分辨的 {var_name} 变量（需有备注或值内 pin / pt_pin）")
                continue
            sections.append(f"请选择要覆盖的 {var_name} 变量：")
            for token in tokens:
                key = (kind, token)
                nonce = nonce_map.get(key)
                if not nonce:
                    nonce = secrets.token_hex(4)
                    nonce_map[key] = nonce
                    self._pending[nonce] = _Pending(
                        kind=kind, token=token, keyword_hit=keyword_hit,
                        user_id=msg.user_id, created_at=time.time(),
                    )
                for env in candidates:
                    label = " ".join(str(env.get("remarks") or "").split()) or env_pin_from_value(env)
                    buttons.append({"text": _button_text(label),
                                    "callback_data": f"pick:{nonce}:{env['id']}"})
        header = "\n".join(sections) or "请选择要覆盖的变量："
        if not buttons:
            await self._bot.send(header, chat_id=msg.chat_id,
                                 message_thread_id=msg.message_thread_id)
            return
        # 每批最多 99 个变量按钮 + 1 个取消按钮（Telegram 单条消息上限 100 个内联按钮）
        for i in range(0, len(buttons), 99):
            chunk = buttons[i:i + 99]
            batch_id = secrets.token_hex(4)
            self._batches[batch_id] = list({b["callback_data"].split(":")[1] for b in chunk})
            rows = [[b] for b in chunk]
            rows.append([{"text": "取消", "callback_data": f"cancel:{batch_id}"}])
            await self._bot.send(header if i == 0 else "请选择要覆盖的变量：",
                                 chat_id=msg.chat_id,
                                 message_thread_id=msg.message_thread_id,
                                 reply_markup={"inline_keyboard": rows})

    async def handle_callback(self, cb: CallbackQuery) -> None:
        self._prune_pending()
        if not self.allowed(cb):
            log.warning("拒绝白名单外按钮用户 id=%s", cb.user_id)
            if self.cfg.get("TG_ReplyUnauthorized"):
                await self._bot.answer_callback_query(cb.id, UNAUTHORIZED_TEXT)
            return
        await self._bot.answer_callback_query(cb.id)
        try:
            if cb.data.startswith("cron:"):
                await self._cb_cron(cb)
            elif cb.data.startswith("pick:"):
                await self._cb_pick(cb)
            elif cb.data.startswith("cancel:"):
                await self._cb_cancel(cb)
            else:
                log.warning("未知按钮回调数据：%s", cb.data[:80])
        except QingLongError as exc:
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, f"青龙执行失败：{exc}")
        except Exception as exc:  # noqa: BLE001
            log.exception("处理按钮回调异常")
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, f"处理失败：{exc}")

    async def _cb_cron(self, cb: CallbackQuery) -> None:
        cron_id = cb.data.split(":", 1)[1]
        if cron_id == "cancel":
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, "已取消")
            return
        if not cron_id.isdecimal() or int(cron_id) <= 0:
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, "按钮已失效，请重新发送 /cron")
            return
        ql = QingLongClient(self.cfg)
        try:
            if not ql.configured:
                raise QingLongError("青龙未配置")
            crons = await ql.list_crons()
            name = next((str(c.get("name") or "") for c in crons
                         if str(c.get("id")) == cron_id), "")
            await ql.run_crons([int(cron_id)])
            await self._bot.edit_message_text(cb.chat_id, cb.message_id,
                                              f"已触发任务 {name or f'任务 {cron_id}'}")
        finally:
            await ql.aclose()

    async def _cb_pick(self, cb: CallbackQuery) -> None:
        parts = cb.data.split(":")
        if len(parts) != 3 or not parts[2].isdecimal():
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, "按钮已失效，请重新发送凭据")
            return
        nonce, env_id = parts[1], int(parts[2])
        pending = self._pending.get(nonce)
        if pending is None or pending.user_id != cb.user_id:
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, "按钮已过期，请重新发送凭据")
            return
        self._invalidate_batch_of(nonce)
        self._pending.pop(nonce, None)
        var_name = (str(self.cfg.get("QL_CKEnvName") or "JD_COOKIE") if pending.kind == "ck"
                    else str(self.cfg.get("QL_WSCKEnvName") or "JD_WSCK"))
        ql = QingLongClient(self.cfg)
        try:
            if not ql.configured:
                raise QingLongError("青龙未配置")
            envs = await ql.list_envs(var_name)
            env = next((e for e in envs if str(e.get("id")) == str(env_id)), None)
            if env is None:
                raise QingLongError("所选变量不存在")
            try:
                new_value, pin = build_replacement_value(env, pending.kind, pending.token,
                                                         pending.keyword_hit)
            except ValueError as exc:
                await self._bot.edit_message_text(cb.chat_id, cb.message_id, str(exc))
                return
            await ql.update_env(env_id, var_name, new_value)
            if str(env.get("status") or 0) != "0":
                try:
                    await ql.enable_envs([env_id])
                except QingLongError as exc:
                    raise QingLongError(f"值已更新，但启用失败：{exc}") from exc
            kind_desc = "CK" if pending.kind == "ck" else (
                "jskey" if "jskey=" in new_value else "wskey")
            reply = summarize_ingest({"items": [{"pin": pin, "msg": f"更新 {var_name}（{kind_desc}）"}]})
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, reply)
        finally:
            await ql.aclose()

    async def _cb_cancel(self, cb: CallbackQuery) -> None:
        batch_id = cb.data.split(":", 1)[1]
        nonces = self._batches.pop(batch_id, None)
        if nonces is None:
            await self._bot.edit_message_text(cb.chat_id, cb.message_id, "按钮已过期，请重新发送凭据")
            return
        for n in nonces:
            self._pending.pop(n, None)
        await self._bot.edit_message_text(cb.chat_id, cb.message_id, "已取消")
