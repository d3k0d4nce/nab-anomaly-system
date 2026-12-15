from __future__ import annotations

import os
from typing import Any, Dict, Optional

import httpx


class NabApiError(RuntimeError):
    pass


class NabClient:
    """Session-authenticated client for the running service.

    Goes through the HTTP API rather than the database so that role checks
    and the alert audit log apply to MCP actions exactly as to the UI.
    """

    def __init__(
        self,
        base_url: str,
        login: str,
        password: str,
        transport: Optional[httpx.BaseTransport] = None,
        timeout: float = 30.0,
    ) -> None:
        self._login = login
        self._password = password
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )
        self._authenticated = False

    @classmethod
    def from_env(cls) -> "NabClient":
        login = os.getenv("NAB_MCP_LOGIN", "")
        password = os.getenv("NAB_MCP_PASSWORD", "")
        if not login or not password:
            raise NabApiError("NAB_MCP_LOGIN and NAB_MCP_PASSWORD must be set")
        return cls(os.getenv("NAB_MCP_URL", "http://localhost:8081"), login, password)

    def close(self) -> None:
        self._http.close()

    def authenticate(self) -> None:
        self._http.cookies.clear()
        resp = self._send(
            "POST",
            "/login",
            data={"username": self._login, "password": self._password, "next": "/"},
        )
        # Success is a 303 redirect with a session cookie; a bad password is 401 + HTML.
        if resp.status_code != 303:
            raise NabApiError(f"login failed for '{self._login}' (HTTP {resp.status_code})")
        self._authenticated = True

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
    ) -> Any:
        if not self._authenticated:
            self.authenticate()
        params = {k: v for k, v in (params or {}).items() if v is not None}
        resp = self._send(method, path, params=params, json=json)
        if resp.status_code == 401:
            # Session expired (8 h max_age) or the service restarted with a new secret.
            self.authenticate()
            resp = self._send(method, path, params=params, json=json)
        if resp.status_code >= 400:
            raise NabApiError(f"{method} {path}: HTTP {resp.status_code}: {_detail(resp)}")
        return resp.json()

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise NabApiError(f"service unreachable at {self._http.base_url}: {exc}") from exc

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        return self.request("POST", path, json=body)


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200]
    if isinstance(body, dict) and "detail" in body:
        return str(body["detail"])
    return str(body)[:200]
