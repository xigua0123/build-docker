"""统一 HTTP 客户端工厂（可选代理与超时）。"""

from __future__ import annotations

from typing import Any

import httpx

SOCKS_SCHEMES = ("socks5://", "socks5h://")


def proxy_for(value: Any) -> str | None:
    p = str(value or "").strip()
    if not p:
        return None
    if p.startswith("socks5h://"):
        return "socks5://" + p[len("socks5h://"):]
    return p


def new_client(proxy: Any = "", timeout: float = 15.0, **kwargs: Any) -> httpx.AsyncClient:
    p = proxy_for(proxy)
    return httpx.AsyncClient(proxy=p, timeout=timeout, follow_redirects=True, **kwargs)
