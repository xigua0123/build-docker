"""jdbot 入口：python main.py 启动 Telegram 长轮询。

仅面向局域网使用：无 Web 服务、无数据库；轮询 offset 持久化到 data/tg_offset.txt。
"""

from __future__ import annotations

import asyncio
import logging
import sys

from jdbot import __version__
from jdbot.bot import BotHandler
from jdbot.config import BASE_DIR, Config
from jdbot.qinglong import QingLongClient
from jdbot.telegram import TelegramBot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)


def main() -> None:
    try:
        cfg = Config()
    except Exception as exc:  # noqa: BLE001
        print(f"配置加载失败：{exc}", file=sys.stderr)
        sys.exit(1)

    problems = Config.validate(cfg.as_dict())
    if problems:
        print("配置不完整：", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print("请编辑 config.yaml（可参考 config.example.yaml）后重试。", file=sys.stderr)
        sys.exit(1)

    data_dir = BASE_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    bot = TelegramBot(cfg, data_dir / "tg_offset.txt")
    handler = BotHandler(cfg, bot.send)

    async def run() -> None:
        bot.running = True
        ok, msg = await QingLongClient(cfg).test()
        print(f"jdbot v{__version__} 启动（仅局域网使用）", flush=True)
        print(f"青龙连通性：{msg}", flush=True)
        print("Telegram 长轮询已启动，按 Ctrl+C 退出。", flush=True)
        try:
            await bot._poll(handler.handle)
        finally:
            bot.running = False

    try:
        asyncio.run(run())
    except (KeyboardInterrupt, InterruptedError):
        print("\n已退出。", flush=True)


if __name__ == "__main__":
    main()
