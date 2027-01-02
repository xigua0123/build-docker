"""青龙面板 OpenAPI 客户端（精简版）：环境变量读写、任务/脚本运行与连通性测试。

请求、认证、401 重试逻辑与 ifox-send / ifox 同源；新增单个 AsyncClient 复用与显式 aclose()。
"""

from __future__ import annotations

import json
import time
from typing import Any

from .http import new_client
from .security import split_list


class QingLongError(Exception):
    pass


def parse_cron_ids(value: Any) -> tuple[list[int], list[str]]:
    """把任务 ID 配置/列表拆成 (合法正整数列表, 非法值列表)，按整数去重保序。"""
    if isinstance(value, (list, tuple, set)):
        raw: list[str] = []
        for item in value:
            raw.extend(split_list(item))
    else:
        raw = split_list(value)
    clean: list[int] = []
    seen: set[int] = set()
    bad: list[str] = []
    for s in raw:
        if s.isdecimal():
            try:
                n = int(s)
            except ValueError:
                bad.append(s)
                continue
            if n > 0:
                if n not in seen:
                    seen.add(n)
                    clean.append(n)
            else:
                bad.append(s)
        else:
            bad.append(s)
    return clean, bad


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
        if not isinstance(data, dict):
            raise QingLongError("青龙认证失败：返回非对象 JSON 数据")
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
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = await client.request(
                    method, f"{self.url}{path}", params=params, json=json_body, headers=headers
                )
            except Exception as exc:  # noqa: BLE001
                raise QingLongError(f"连接青龙失败：{exc}") from exc
            if resp.status_code in (401, 403) and not self.static_token and attempt == 0:
                token = await self._token(client, force=True)
                continue
            if resp.status_code >= 400:
                raise QingLongError(f"青龙返回 HTTP {resp.status_code}：{resp.text[:160]}")
            if not expect_json:
                return resp.text[:4000]
            try:
                data = resp.json()
            except ValueError as exc:
                raise QingLongError("青龙返回非 JSON 数据") from exc
            if not isinstance(data, dict):
                raise QingLongError("青龙返回非对象 JSON 数据")
            if str(data.get("code", "200")) in {"200", "0"}:
                return data.get("data")
            raise QingLongError(f"青龙接口错误：{data.get('message') or data}")

    async def test(self) -> tuple[bool, str]:
        """连通性自检：只调用 /open/envs，仅需 envs 权限（不请求 /open/system）。"""
        try:
            data = await self._request("GET", "/open/envs")
            count = len(data) if isinstance(data, list) else 0
            return True, f"连接成功（环境变量 {count} 条）"
        except QingLongError as exc:
            return False, str(exc)

    async def list_crons(self) -> list[dict[str, Any]]:
        """兼容新旧青龙：旧版 data 为任务数组，新版为 {"data": [...], "total": N}。"""
        data = await self._request("GET", "/open/crons")
        rows = data
        if isinstance(data, dict):
            rows = data.get("data") or data.get("crons") or []
        if not isinstance(rows, list):
            return []
        return [c for c in rows if isinstance(c, dict)]

    async def run_crons(self, ids: Any) -> Any:
        clean, _bad = parse_cron_ids(ids)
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

    async def update_env(self, env_id: Any, name: str, value: str) -> Any:
        """只覆盖环境变量的值：请求体仅含 id / name / value。

        不提交 remarks、labels、status：青龙服务端在缺少 remarks / labels 时会保留变量原有的
        备注与标签；如需启用已禁用的变量，另调用 ``enable_envs()``。
        """
        return await self._request("PUT", "/open/envs", json_body={
            "id": env_id, "name": name, "value": value,
        })

    async def enable_envs(self, ids: list[Any]) -> Any:
        """启用环境变量（青龙 PUT /open/envs/enable，请求体为 ID 数组）。

        该接口只修改 status=0，不影响备注、标签和变量值。
        """
        body: list[int] = []
        seen: set[int] = set()
        for x in ids:
            if isinstance(x, bool):
                continue
            if isinstance(x, (int, float)):
                n = int(x)
            elif str(x).strip().isdecimal():
                try:
                    n = int(str(x).strip())
                except ValueError:
                    continue
            else:
                continue
            if n > 0 and n not in seen:
                seen.add(n)
                body.append(n)
        if not body:
            return None
        return await self._request("PUT", "/open/envs/enable", json_body=body)
