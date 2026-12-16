import json

import httpx
import pytest

from backend.mcp_server.client import NabApiError, NabClient


class FakeService:
    """Mimics the session flow: POST /login sets a cookie, API needs it."""

    def __init__(self, password="pw"):
        self.password = password
        self.valid_sessions = set()
        self.calls = []

    def expire_sessions(self):
        self.valid_sessions.clear()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/login":
            form = dict(x.split("=") for x in request.content.decode().split("&"))
            if form.get("password") != self.password:
                return httpx.Response(401, text="<html>bad</html>")
            sid = f"s{len(self.valid_sessions) + len(self.calls)}"
            self.valid_sessions.add(sid)
            return httpx.Response(303, headers={"location": "/", "set-cookie": f"session={sid}; Path=/"})
        if request.headers.get("cookie", "").removeprefix("session=") not in self.valid_sessions:
            return httpx.Response(401, json={"detail": "Authentication required"})
        if request.url.path == "/alerts/404":
            return httpx.Response(404, json={"detail": "Alert not found"})
        body = json.loads(request.content) if request.content else None
        return httpx.Response(200, json={"path": request.url.path, "body": body})


def make_client(service, password="pw"):
    return NabClient("http://nab", "operator", password, transport=httpx.MockTransport(service))


def test_logs_in_lazily_and_reuses_session():
    svc = FakeService()
    c = make_client(svc)
    assert c.get("/series")["path"] == "/series"
    c.get("/stats")
    assert [p for _, p, _ in svc.calls] == ["/login", "/series", "/stats"]


def test_drops_none_params():
    svc = FakeService()
    make_client(svc).get("/alerts", limit=5, status="OPEN", series=None)
    assert svc.calls[-1][2] == {"limit": "5", "status": "OPEN"}


def test_relogs_once_when_session_expires():
    svc = FakeService()
    c = make_client(svc)
    c.get("/series")
    svc.expire_sessions()
    assert c.post("/alerts/7/ack")["path"] == "/alerts/7/ack"
    assert [p for _, p, _ in svc.calls] == ["/login", "/series", "/alerts/7/ack", "/login", "/alerts/7/ack"]


def test_bad_password_raises():
    with pytest.raises(NabApiError, match="login failed"):
        make_client(FakeService(), password="wrong").get("/series")


def test_http_error_carries_detail():
    with pytest.raises(NabApiError, match="HTTP 404: Alert not found"):
        make_client(FakeService()).get("/alerts/404")


def test_post_sends_json_body():
    out = make_client(FakeService()).post("/alerts/3/close", {"comment": "ok"})
    assert out["body"] == {"comment": "ok"}


def test_from_env_requires_credentials(monkeypatch):
    monkeypatch.delenv("NAB_MCP_LOGIN", raising=False)
    monkeypatch.delenv("NAB_MCP_PASSWORD", raising=False)
    with pytest.raises(NabApiError, match="must be set"):
        NabClient.from_env()


def test_server_exposes_tools(monkeypatch):
    pytest.importorskip("mcp")
    import asyncio

    from backend.mcp_server import server

    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert {"list_alerts", "get_alert", "monitoring_summary", "check_alert", "close_alert"} <= names

    svc = FakeService()
    monkeypatch.setattr(server, "_client", make_client(svc))
    server.list_alerts(limit=3, status="ACTIVE")
    assert svc.calls[-1][1:] == ("/alerts", {"limit": "3", "status": "ACTIVE"})


def test_unreachable_service_is_reported():
    def refuse(request):
        raise httpx.ConnectError("refused")

    c = NabClient("http://nab", "operator", "pw", transport=httpx.MockTransport(refuse))
    with pytest.raises(NabApiError, match="service unreachable at http://nab"):
        c.get("/series")
