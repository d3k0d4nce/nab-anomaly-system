from __future__ import annotations

import hmac
import os
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from ...core import security as auth
from ...core import versioning
from ...core.db import connect
from ...infrastructure import repository as repo
from ...services import monitoring
from ...web import monitoring_charts
from ...web import monitoring_views as views
from ..dependencies import authorize_user, current_user, require_role

router = APIRouter()


def _snapshot(service) -> Dict[str, Any]:
    with connect(service.cfg) as conn:
        overview = monitoring.collect(conn, service.cfg)
        versions = repo.fetch_model_versions(conn)
        events = repo.fetch_ops_events(conn)
    return {"overview": overview, "versions": versions, "events": events}


@router.get("/monitoring", response_class=HTMLResponse)
def monitoring_page(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login?next=/monitoring", status_code=303)
    data = _snapshot(request.app.state.service)
    html = views.monitoring_html(
        user,
        data["overview"],
        data["versions"],
        data["events"],
        is_admin=auth.role_allows(user["role"], "admin"),
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store, max-age=0"})


@router.get("/monitoring/partials")
def monitoring_partials(
    request: Request,
    user: Dict[str, Any] = Depends(require_role("operator")),
) -> JSONResponse:
    data = _snapshot(request.app.state.service)
    return JSONResponse(
        views.partials(
            data["overview"],
            data["versions"],
            data["events"],
            is_admin=auth.role_allows(user["role"], "admin"),
        )
    )


@router.get("/monitoring/summary")
def monitoring_summary(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        return monitoring.collect(conn, service.cfg)


@router.get("/monitoring/chart.png")
def monitoring_chart(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("operator")),
):
    service = request.app.state.service
    s = monitoring.settings(service.cfg)
    with connect(service.cfg) as conn:
        snapshots = repo.fetch_snapshots(conn, int(s["chart_minutes"]))
    return Response(
        content=monitoring_charts.render_trends(snapshots, s["thresholds"]),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/versions")
def versions(
    request: Request,
    limit: int = 20,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> List[Dict[str, Any]]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        return repo.fetch_model_versions(conn, limit=limit)


@router.post("/versions/{model_version}/activate")
def activate_version(
    request: Request,
    model_version: str,
    user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        known = {v["model_version"] for v in repo.fetch_model_versions(conn, limit=1000)}
        previous = repo.fetch_active_model_version(conn)
    if model_version not in known:
        raise HTTPException(status_code=404, detail="Версия модели не найдена")
    try:
        activated = versioning.activate_files(service.cfg, model_version)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with connect(service.cfg) as conn:
        repo.set_active_model(conn, model_version)
        repo.insert_log(
            conn, None, None, "MODEL",
            f"{user.get('login')} активировал {model_version} (было {previous or '—'})",
        )
    # Manual points must be scored by the newly active detectors too.
    service.runtimes.clear()  # immediate; other processes notice the file change
    return {"active": model_version, "previous": previous, "series": activated}


def _set_paused(request: Request, user: Dict[str, Any], paused: bool) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        count = repo.set_stream_paused(conn, paused)
        if count == 0:
            raise HTTPException(status_code=409, detail="Поток ещё не запускался")
        repo.insert_log(
            conn, None, None, "STREAM",
            f"{user.get('login')} {'поставил поток на паузу' if paused else 'продолжил поток'}",
        )
    return {"paused": paused, "series": count}


@router.post("/stream/pause")
def pause_stream(request: Request, user: Dict[str, Any] = Depends(require_role("admin"))) -> Dict[str, Any]:
    return _set_paused(request, user, True)


@router.post("/stream/resume")
def resume_stream(request: Request, user: Dict[str, Any] = Depends(require_role("admin"))) -> Dict[str, Any]:
    return _set_paused(request, user, False)


def _metrics_token_ok(request: Request) -> bool:
    token = os.getenv("NAB_METRICS_TOKEN", "")
    header = request.headers.get("authorization", "")
    return bool(token) and hmac.compare_digest(header.encode(), f"Bearer {token}".encode())


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request) -> PlainTextResponse:
    """Prometheus exposition: a session or `Authorization: Bearer $NAB_METRICS_TOKEN`."""
    if not _metrics_token_ok(request):
        authorize_user(current_user(request), "operator")
    service = request.app.state.service
    with connect(service.cfg) as conn:
        overview = monitoring.collect(conn, service.cfg)
    return PlainTextResponse(
        monitoring.render_prometheus(overview),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
