"""jdbot 入口：python main.py 启动 Telegram 长轮询。

自用小规模部署：无 Web 服务、无数据库、无入站端口；配置与轮询 offset 都保存在 data/ 目录下
（data/Config.yaml 与 data/tg_offset.txt，不读取环境变量）。
"""

from __future__ import annotations

import asyncio
import logging
import sys

from jdbot import __version__
from jdbot.bot import BotHandler
from jdbot.config import Config, data_dir, ensure_config
from jdbot.qinglong import QingLongClient
from jdbot.telegram import TelegramBot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
# httpx 的 INFO 请求日志会打印完整 URL（含 Telegram bot token），关闭以免泄露令牌并减少日志量
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("jdbot.main")


def main() -> None:
    try:
        cfg_file, created = ensure_config()
    except Exception as exc:  # noqa: BLE001
        print(f"配置初始化失败：{exc}", file=sys.stderr)
        sys.exit(1)
    if created:
        print(f"首次运行：已从 config.example.yaml 生成默认配置 {cfg_file}", flush=True)

    try:
        cfg = Config(cfg_file)
    except Exception as exc:  # noqa: BLE001
        print(f"配置加载失败：{exc}", file=sys.stderr)
        sys.exit(1)

    if cfg.unknown_keys:
        print(f"提示：{cfg_file} 含未识别配置项，已忽略：" + ", ".join(cfg.unknown_keys),
              file=sys.stderr)

    problems = Config.validate(cfg.as_dict())
    if problems:
        print("配置不完整：", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        if created:
            print(f"已生成默认配置 {cfg_file}，请填写后重新启动。", file=sys.stderr)
        else:
            print(f"请编辑 {cfg_file}（可参考 config.example.yaml）后重试。", file=sys.stderr)
        sys.exit(1)

    ddir = data_dir()
    bot = TelegramBot(cfg, ddir / "tg_offset.txt")
    handler = BotHandler(cfg, bot)

    async def run() -> None:
        ok, msg = await bot.check_connection()
        if not ok:
            print(f"Telegram 启动检查失败：{msg}", file=sys.stderr)
            print("请检查 TG_BotToken、代理（TG_Proxy / OutboundProxy）与网络后重试。",
                  file=sys.stderr)
            await bot.aclose()
            raise SystemExit(1)
        print(f"jdbot v{__version__} 启动（无入站端口）", flush=True)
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
            await bot.poll(handler.handle, handler.handle_callback)
        finally:
            await bot.aclose()

    try:
        asyncio.run(run())
    except (KeyboardInterrupt, InterruptedError):
        print("\n已退出。", flush=True)


if __name__ == "__main__":
    main()
