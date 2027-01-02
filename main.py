"""jdbot 入口：python main.py 启动 Telegram 长轮询。

仅面向局域网使用：无 Web 服务、无数据库；轮询 offset 持久化到 data/tg_offset.txt
（数据目录可用 JDBOT_DATA_DIR 覆盖）。
"""

from __future__ import annotations

import asyncio
import logging
import sys

from jdbot import __version__
from jdbot.bot import BotHandler
from jdbot.config import Config, data_dir
from jdbot.qinglong import QingLongClient
from jdbot.security import split_list
from jdbot.telegram import TelegramBot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("jdbot.main")


def main() -> None:
    try:
        cfg = Config()
    except Exception as exc:  # noqa: BLE001
        print(f"配置加载失败：{exc}", file=sys.stderr)
        sys.exit(1)

    if cfg.unknown_keys:
        print("提示：Config.yaml 含未识别配置项，已忽略：" + ", ".join(cfg.unknown_keys),
              file=sys.stderr)

    problems = Config.validate(cfg.as_dict())
    if problems:
        print("配置不完整：", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print("请编辑 Config.yaml（可参考 config.example.yaml）后重试。", file=sys.stderr)
        sys.exit(1)

    if any(x in {"@all", "*"} for x in split_list(cfg.get("TG_AllowedUsers"))):
        print("警告：TG_AllowedUsers 允许所有人（@all/*），任何能找到机器人的人都能写入青龙"
              "凭据并触发任务，请确认这是有意配置。", file=sys.stderr)

    ddir = data_dir()
    ddir.mkdir(parents=True, exist_ok=True)
    bot = TelegramBot(cfg, ddir / "tg_offset.txt")
    handler = BotHandler(cfg, bot.send)

    async def run() -> None:
        ok, msg = await bot.check_connection()
        if not ok:
            print(f"Telegram 启动检查失败：{msg}", file=sys.stderr)
            print("请检查 TG_BotToken、代理（TG_Proxy / OutboundProxy）与网络后重试。",
                  file=sys.stderr)
            await bot.aclose()
            raise SystemExit(1)
        print(f"jdbot v{__version__} 启动（仅局域网使用）", flush=True)
        print(f"Telegram 已连接：{msg}", flush=True)

        ql = QingLongClient(cfg)
        ql_ok, ql_msg = await ql.test()
        await ql.aclose()
        if ql_ok:
            print(f"青龙连通性：{ql_msg}", flush=True)
        else:
            log.error("青龙连通性检查失败：%s（机器人仍会启动，收到凭据时可能失败）", ql_msg)

        print("Telegram 长轮询已启动，按 Ctrl+C 退出。", flush=True)
        try:
            await bot.poll(handler.handle)
        finally:
            await bot.aclose()

    try:
        asyncio.run(run())
    except (KeyboardInterrupt, InterruptedError):
        print("\n已退出。", flush=True)


if __name__ == "__main__":
    main()
