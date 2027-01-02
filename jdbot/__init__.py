"""jdbot — Telegram 机器人接收 wskey / jskey / CK，按 ifox 同源规则同步到青龙环境变量。

从 ifox-send / ifox-test 拆出，仅保留 Telegram 长轮询渠道与凭据下发能力；
wskey 的解析、校验与同步规则与原项目同源，wskey → jskey 的关键字改写由配置文件
``WSKEY_JSKEY_KEYWORDS`` 控制（无内置关键字）。
"""

__version__ = "0.1.0"
