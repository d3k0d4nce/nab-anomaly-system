from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from ...analytics.sandbox import SCENARIO_ORDER, read_history
from ...core import security as auth
from ...web import sandbox_views
from ..dependencies import current_user, require_role

router = APIRouter()


def load_report(request: Request) -> Optional[Dict[str, Any]]:
    service = request.app.state.service
    path = Path(service.cfg["paths"]["reports"]) / "stage5_report.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _forbidden() -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang='ru'><meta charset='utf-8'>"
        "<title>403 — песочница</title>"
        "<body style='font-family:system-ui;padding:40px'>"
        "<h1>403</h1><p>Песочница доступна только администратору.</p>"
        "<p><a href='/'>Вернуться к алертам</a></p></body></html>",
        status_code=403,
    )


@router.get("/sandbox", response_class=HTMLResponse)
def sandbox_page(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login?next=/sandbox", status_code=303)
    if not auth.role_allows(user["role"], "admin"):
        return _forbidden()
    runner = request.app.state.sandbox_runner
    return HTMLResponse(
        sandbox_views.sandbox_html(
            user,
            load_report(request),
            state=runner.status(),
            history=read_history(request.app.state.service.cfg),
        ),
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@router.post("/sandbox/run")
def sandbox_run(
    request: Request,
    series: Optional[str] = None,
    scenarios: Optional[str] = None,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> JSONResponse:
    selected = None
    if scenarios:
        selected = [item.strip() for item in scenarios.split(",") if item.strip()]
        unknown = sorted(set(selected) - set(SCENARIO_ORDER))
        if unknown:
            return JSONResponse(
                {"detail": f"Неизвестные сценарии: {', '.join(unknown)}"},
                status_code=400,
            )
    runner = request.app.state.sandbox_runner
    started = runner.start(
        cfg_path=request.app.state.cfg_path,
        series_name=series or None,
        scenarios=selected,
    )
    if not started:
        return JSONResponse(
            {"detail": "Песочница уже запущена", "state": runner.status()},
            status_code=409,
        )
    return JSONResponse({"state": runner.status()}, status_code=202)


@router.get("/sandbox/status")
def sandbox_status(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    return {"state": request.app.state.sandbox_runner.status()}


@router.get("/sandbox/summary")
def sandbox_summary(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    return load_report(request) or {"detail": "Отчёт песочницы ещё не построен"}


@router.get("/sandbox/history")
def sandbox_history(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    return {"history": read_history(request.app.state.service.cfg)}
