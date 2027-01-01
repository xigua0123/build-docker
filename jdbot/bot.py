"""入站消息处理：白名单校验 + 凭据识别 + 青龙下发 + /ck 联动运行任务。

指令只保留 /ck（精简自 ifox-send commands.py）：
  /ck <内容>  按 ifox 规则解析 CK / wskey / jskey 并写入青龙；
              有成功入库条目时，联动运行 config.yaml 配置的青龙定时任务（CK_RunCronIDs）
              或脚本（CK_RunScript [+ CK_RunScriptPath]）。
直接发送凭据文本 / JSON（不含 /ck 前缀）同样自动入库，但不触发联动任务。
"""

from __future__ import annotations

import logging
from typing import Any

from .credentials import (
    ingest_to_qinglong, mask_secret_text, parse_credentials, summarize_ingest,
)
from .qinglong import QingLongClient, QingLongError
from .security import sender_allowed, split_list
from .telegram import InboundMessage

log = logging.getLogger("jdbot.bot")

HELP_TEXT = (
    "jdbot · 青龙凭据下发\n"
    "/ck <内容> 解析 CK / wskey / jskey 写入青龙，成功后自动运行指定任务/脚本\n"
    "直接发送 CK / wskey / jskey 文本或 JSON（含多条、含“特价”）也会自动写入青龙\n"
    "环境变量名：JD_COOKIE（CK）/ JD_WSCK（wskey、jskey），可在 config.yaml 修改"
)

ALIAS = {
    "ck": "ck",
}


def parse_command(text: str) -> tuple[str, str]:
    """把原始消息解析为 (action, arg)。"""
    raw = str(text or "").strip()
    if not raw:
        return "", ""
    # 群聊中 @机器人 前缀
    if raw.startswith("@"):
        parts = raw.split(None, 1)
        raw = parts[1].strip() if len(parts) > 1 else ""
        if not raw:
            return "", ""
    head, _, rest = raw.partition(" ")
    head = head.strip().lower()
    cmd = head[1:] if head.startswith("/") else head
    action = ALIAS.get(cmd)
    if action:
        return action, rest.strip()
    return "plain", raw


class BotHandler:
    def __init__(self, cfg: Any, send: Any):
        self.cfg = cfg
        self._send = send  # async send(text, *, chat_id) -> bool

    def allowed(self, msg: InboundMessage) -> bool:
        return sender_allowed(msg.user_id, self.cfg.get("TG_AllowedUsers"))

    async def handle(self, msg: InboundMessage) -> None:
        if not self.allowed(msg):
            log.info("拒绝白名单外用户 %s（%s）：%s", msg.sender_name or msg.user_id,
                     msg.user_id, mask_secret_text(msg.text))
            await self._send("无权访问：请联系管理员把你的 ID 加入 TG_AllowedUsers。", chat_id=msg.chat_id)
            return
        action, arg = parse_command(msg.text)
        log.info("收到消息 user=%s action=%s content=%s", msg.user_id, action,
                 mask_secret_text(msg.text)[:500])
        try:
            reply = await self._execute(action, arg)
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
            await self._send(reply, chat_id=msg.chat_id)

    async def _run_linked(self, ql: QingLongClient) -> list[str]:
        """/ck 成功入库后联动运行青龙任务 / 脚本（按配置，可都不配）。"""
        out: list[str] = []
        ids = [x for x in split_list(self.cfg.get("CK_RunCronIDs")) if x.lstrip("-").isdigit()]
        if ids:
            cron_ids = [int(x) for x in ids]
            out.append(ql.format_result(f"已触发定时任务 {cron_ids}", await ql.run_crons(cron_ids)))
        script = str(self.cfg.get("CK_RunScript") or "").strip()
        if script:
            out.append(ql.format_result(
                f"已触发脚本 {script}",
                await ql.run_script(script, str(self.cfg.get("CK_RunScriptPath") or "").strip()),
            ))
        return out

    async def _execute(self, action: str, arg: str) -> str:
        ql = QingLongClient(self.cfg)
        if action == "ck":
            if not arg:
                return ("用法：/ck pt_key=..;pt_pin=..; 或 /ck pin=..;wskey=..; 或 /ck <JSON>；"
                        "成功入库后自动运行青龙指定任务/脚本（见 config.yaml）")
            if not ql.configured:
                return ("青龙面板尚未配置：请在 config.yaml 填写 QL_URL 及 "
                        "QL_ClientID/QL_ClientSecret（或 QL_Token）。")
            summary = await ingest_to_qinglong(self.cfg, arg, source="command")
            if summary.get("empty"):
                return "未识别到有效的 CK / wskey / jskey"
            lines = [summarize_ingest(summary)]
            if not summary.get("failed"):
                lines.extend(await self._run_linked(ql))
            return "\n".join(lines)[:4000]
        # 普通消息：按 ifox 的 CK / wskey / jskey 规则识别，含凭据则入库（不触发联动任务）
        creds = parse_credentials(arg)
        if creds:
            if not ql.configured:
                return ("青龙面板尚未配置：请在 config.yaml 填写 QL_URL 及 "
                        "QL_ClientID/QL_ClientSecret（或 QL_Token）。")
            summary = await ingest_to_qinglong(self.cfg, arg, source="message")
            return summarize_ingest(summary)
        return HELP_TEXT
