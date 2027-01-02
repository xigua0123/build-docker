"""入站消息处理：白名单校验 + 凭据识别 + 青龙下发 + /ck 联动运行任务。

指令只保留 /ck（精简自 ifox-send commands.py）：
  /ck <内容>  按 ifox 规则解析 CK / wskey / jskey 并写入青龙；
              所有条目都写入成功后，联动运行 data/Config.yaml 配置的青龙定时任务（CK_RunCronIDs）
              或脚本（CK_RunScript [+ CK_RunScriptPath]）。
直接发送凭据文本 / JSON（不含 /ck 前缀）同样自动入库，但不触发联动任务。
"""

from __future__ import annotations

import logging
from typing import Any

from .credentials import (
    ingest_to_qinglong, jskey_keywords_from_cfg, mask_secret_text, parse_credentials,
    summarize_ingest,
)
from .qinglong import QingLongClient, QingLongError, parse_cron_ids
from .security import senders_allowed
from .telegram import InboundMessage

log = logging.getLogger("jdbot.bot")

UNAUTHORIZED_TEXT = "无权访问：请联系管理员把你的 ID 加入 TG_AllowedUsers。"
QL_NOT_CONFIGURED_TEXT = (
    "青龙面板尚未配置：请在 data/Config.yaml 填写 QL_URL 及 "
    "QL_ClientID/QL_ClientSecret（或 QL_Token）。"
)


def help_text(cfg: Any) -> str:
    ck_env = str(cfg.get("QL_CKEnvName") or "JD_COOKIE")
    wsk_env = str(cfg.get("QL_WSCKEnvName") or "JD_WSCK")
    kws = jskey_keywords_from_cfg(cfg)
    kw_desc = "|".join(kws) if kws else "未配置"
    return (
        "jdbot · 青龙凭据下发\n"
        "/ck <内容> 解析 CK / wskey / jskey 写入青龙，成功后自动运行指定任务/脚本\n"
        "直接发送 CK / wskey / jskey 文本或 JSON（含多条）也会自动写入青龙\n"
        f"wskey 命中关键字（WSKEY_JSKEY_KEYWORDS：{kw_desc}）或写作 jskey= 时，"
        "统一改写为 pin=xxx;jskey=xxx;\n"
        f"环境变量名：{ck_env}（CK）/ {wsk_env}（wskey、jskey），可在 data/Config.yaml 修改"
    )


def parse_command(text: str) -> tuple[str, str]:
    """把原始消息解析为 (action, arg)。

    * 支持群聊 ``@机器人`` 前缀（``@bot /ck ...``）与命令后缀（``/ck@bot ...``）；
    * 按任意空白切分，支持 ``/ck`` 后直接换行粘贴多行凭据。
    """
    raw = str(text or "").strip()
    if not raw:
        return "", ""
    # 群聊中 @机器人 前缀
    if raw.startswith("@"):
        parts = raw.split(None, 1)
        raw = parts[1].strip() if len(parts) > 1 else ""
        if not raw:
            return "", ""
    parts = raw.split(None, 1)
    head = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    cmd = head[1:] if head.startswith("/") else head
    cmd = cmd.split("@", 1)[0]      # /ck@mybot → ck
    if cmd == "ck":
        return "ck", rest
    return "plain", raw


class BotHandler:
    def __init__(self, cfg: Any, send: Any):
        self.cfg = cfg
        self._send = send  # async send(text, *, chat_id) -> bool

    def allowed(self, msg: InboundMessage) -> bool:
        return senders_allowed([msg.user_id, msg.username], self.cfg.get("TG_AllowedUsers"))

    async def handle(self, msg: InboundMessage) -> None:
        if not self.allowed(msg):
            log.warning("拒绝白名单外用户 %s（id=%s）：%s",
                        msg.sender_name or msg.username or "-", msg.user_id,
                        mask_secret_text(msg.text)[:500])
            # 默认静默丢弃，避免向陌生人/群聊暴露机器人；可用 TG_ReplyUnauthorized 打开提示回复
            if self.cfg.get("TG_ReplyUnauthorized"):
                await self._send(UNAUTHORIZED_TEXT, chat_id=msg.chat_id,
                                 message_thread_id=msg.message_thread_id)
            return
        action, arg = parse_command(msg.text)
        log.info("收到消息 user=%s action=%s content=%s", msg.user_id, action,
                 mask_secret_text(msg.text)[:500])
        try:
            reply = await self._execute(action, arg, msg)
            status = "ok"
        except QingLongError as exc:
            reply = f"青龙执行失败：{exc}"
            status = "error"
        except Exception as exc:  # noqa: BLE001
            log.exception("处理入站消息异常")
            reply = f"处理失败：{exc}"
            status = "error"
        if reply:
            log.info("回复 user=%s action=%s status=%s reply=%s", msg.user_id, action, status,
                     mask_secret_text(reply)[:500])
            await self._send(reply, chat_id=msg.chat_id,
                             message_thread_id=msg.message_thread_id)

    async def _run_linked(self, ql: QingLongClient) -> list[str]:
        """/ck 成功入库后联动运行青龙任务 / 脚本（逐项捕获错误，不影响入库摘要）。"""
        out: list[str] = []
        ids, bad = parse_cron_ids(self.cfg.get("CK_RunCronIDs"))
        if bad:
            out.append(f"CK_RunCronIDs 忽略非法值：{', '.join(bad)}")
        if ids:
            action = f"已触发定时任务 {ids}"
            try:
                out.append(ql.format_result(action, await ql.run_crons(ids)))
            except QingLongError as exc:
                out.append(f"{action}：失败 - {exc}")
        script = str(self.cfg.get("CK_RunScript") or "").strip()
        if script:
            action = f"已触发脚本 {script}"
            try:
                out.append(ql.format_result(
                    action,
                    await ql.run_script(script, str(self.cfg.get("CK_RunScriptPath") or "").strip()),
                ))
            except QingLongError as exc:
                out.append(f"{action}：失败 - {exc}")
        return out

    async def _execute(self, action: str, arg: str, msg: InboundMessage) -> str:
        ql = QingLongClient(self.cfg)
        try:
            if action == "ck":
                if not arg:
                    return ("用法：/ck pt_pin=..;pt_key=..; 或 /ck pin=..;wskey=..; 或 /ck <JSON>；"
                            "成功入库后自动运行青龙指定任务/脚本（见 data/Config.yaml）")
                if not ql.configured:
                    return QL_NOT_CONFIGURED_TEXT
                summary = await ingest_to_qinglong(self.cfg, arg, client=ql)
                if summary.get("empty"):
                    return "未识别到有效的 CK / wskey / jskey"
                lines = [summarize_ingest(summary)]
                if not summary.get("failed"):
                    lines.extend(await self._run_linked(ql))
                return "\n".join(lines)[:4000]
            # 普通消息：按 ifox 的 CK / wskey / jskey 规则识别，含凭据则入库（不触发联动任务）
            creds = parse_credentials(arg, keywords=jskey_keywords_from_cfg(self.cfg))
            if creds:
                if not ql.configured:
                    return QL_NOT_CONFIGURED_TEXT
                summary = await ingest_to_qinglong(self.cfg, arg, entries=creds, client=ql)
                return summarize_ingest(summary)
            # 群聊中的非凭据闲聊不回复帮助，避免刷屏；私聊回复帮助
            if msg.chat_type and msg.chat_type != "private":
                return ""
            return help_text(self.cfg)
        finally:
            await ql.aclose()
