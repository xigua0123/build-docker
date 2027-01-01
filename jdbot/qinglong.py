"""青龙面板 OpenAPI 客户端（精简版）：环境变量读写、任务/脚本运行与连通性测试。

请求、认证、401 重试逻辑与 ifox-send / ifox 同源；新增单个 AsyncClient 复用与显式 aclose()。
"""

from __future__ import annotations

import json
import time
from typing import Any

from .http import new_client


class QingLongError(Exception):
    pass


class QingLongClient:
    def __init__(self, cfg: Any):
        self.cfg = cfg
        self._bearer = ""
        self._token_at = 0.0
        self._http: Any = None

    def _client(self) -> Any:
        if self._http is None:
            self._http = new_client(self.proxy, self.timeout)
        return self._http

    async def aclose(self) -> None:
        client, self._http = self._http, None
        if client is not None:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass

    @property
    def url(self) -> str:
        return str(self.cfg.get("QL_URL") or "").strip().rstrip("/")

    @property
    def static_token(self) -> str:
        return str(self.cfg.get("QL_Token") or "").strip()

    @property
    def proxy(self) -> str:
        return str(self.cfg.get("QL_Proxy") or "").strip()

    @property
    def timeout(self) -> float:
        return float(self.cfg.get("QL_Timeout") or 15)

    @property
    def configured(self) -> bool:
        return bool(self.url and (self.static_token or (
            self.cfg.get("QL_ClientID") and self.cfg.get("QL_ClientSecret"))))

    async def _token(self, client: Any, force: bool = False) -> str:
        if self.static_token:
            return self.static_token
        if self._bearer and not force and time.time() - self._token_at < 3000:
            return self._bearer
        cid = str(self.cfg.get("QL_ClientID") or "").strip()
        secret = str(self.cfg.get("QL_ClientSecret") or "").strip()
        if not cid or not secret:
            raise QingLongError("未配置青龙 client_id / client_secret 或静态 token")
        try:
            resp = await client.get(
                f"{self.url}/open/auth/token",
                params={"client_id": cid, "client_secret": secret},
            )
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise QingLongError(f"连接青龙失败：{exc}") from exc
        if str(data.get("code")) not in {"200", "0"} or not isinstance(data.get("data"), dict):
            raise QingLongError(f"青龙认证失败：{data.get('message') or data}")
        token = str(data["data"].get("token") or "")
        if not token:
            raise QingLongError("青龙认证响应缺少 token")
        self._bearer = token
        self._token_at = time.time()
        return token

    async def _request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                       json_body: Any = None, expect_json: bool = True) -> Any:
        if not self.url:
            raise QingLongError("未配置 QL_URL")
        client = self._client()
        token = await self._token(client)
        headers = {"Authorization": f"Bearer {token}"}
        for attempt in range(2):
            try:
                resp = await client.request(
                    method, f"{self.url}{path}", params=params, json=json_body, headers=headers
                )
            except Exception as exc:  # noqa: BLE001
                raise QingLongError(f"连接青龙失败：{exc}") from exc
            if resp.status_code == 401 and not self.static_token and attempt == 0:
                token = await self._token(client, force=True)
                headers = {"Authorization": f"Bearer {token}"}
                continue
            if resp.status_code >= 400:
                raise QingLongError(f"青龙返回 HTTP {resp.status_code}：{resp.text[:160]}")
            if not expect_json:
                return resp.text[:4000]
            try:
                data = resp.json()
            except ValueError as exc:
                raise QingLongError("青龙返回非 JSON 数据") from exc
            if str(data.get("code", "200")) in {"200", "0"}:
                return data.get("data")
            raise QingLongError(f"青龙接口错误：{data.get('message') or data}")
        raise QingLongError("青龙请求失败")

    async def test(self) -> tuple[bool, str]:
        try:
            data = await self._request("GET", "/open/system")
            ver = (data or {}).get("version", "") if isinstance(data, dict) else ""
            return True, f"连接成功{('，青龙版本 ' + str(ver)) if ver else ''}"
        except QingLongError as exc:
            return False, str(exc)

    async def run_crons(self, ids: list[int]) -> Any:
        clean: list[int] = []
        for i in ids:
            s = str(i).strip()
            if s.isdigit() and int(s) > 0:
                clean.append(int(s))
        if not clean:
            raise QingLongError("请提供有效的定时任务 ID（正整数）")
        return await self._request("PUT", "/open/crons/run", json_body=clean)

    async def run_script(self, filename: str, path: str = "") -> Any:
        filename = str(filename or "").strip()
        if not filename:
            raise QingLongError("请提供脚本文件名")
        body: dict[str, Any] = {"filename": filename}
        if path:
            body["path"] = path
        return await self._request("PUT", "/open/scripts/run", json_body=body)

    @staticmethod
    def format_result(action: str, result: Any) -> str:
        if result is None or result == "":
            return f"{action}：已提交"
        if isinstance(result, str):
            return f"{action}：{result.strip()[:1500]}"
        try:
            return f"{action}：{json.dumps(result, ensure_ascii=False)[:1500]}"
        except Exception:  # noqa: BLE001
            return f"{action}：{str(result)[:1500]}"

    async def list_envs(self, name: str = "") -> list[dict[str, Any]]:
        params = {"searchValue": name} if name else None
        data = await self._request("GET", "/open/envs", params=params)
        items = data if isinstance(data, list) else []
        if name:
            return [e for e in items if isinstance(e, dict) and e.get("name") == name]
        return [e for e in items if isinstance(e, dict)]

    async def create_env(self, name: str, value: str, remarks: str = "") -> Any:
        data = await self._request("POST", "/open/envs",
                                   json_body=[{"name": name, "value": value, "remarks": remarks}])
        if isinstance(data, list):
            return data[0] if data else None
        return data

    async def update_env(self, env_id: Any, name: str, value: str, remarks: str = "",
                         status: int = 0) -> Any:
        return await self._request("PUT", "/open/envs", json_body={
            "id": env_id, "name": name, "value": value, "remarks": remarks, "status": status,
        })
