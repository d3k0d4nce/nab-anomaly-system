from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ...core import security as auth
from ...core.db import connect
from ...infrastructure import repository as repo
from ...services.alerts import alert_view
from ...web import charts, views
from ..dependencies import current_user, require_role, safe_next

router = APIRouter()


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if current_user(request) is not None:
        return RedirectResponse("/", status_code=303)
    return views.login_html(next_url=safe_next(next))


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
):
    service = request.app.state.service
    with connect(service.cfg) as conn:
        user = auth.authenticate(conn, username.strip(), password)
        if user is not None:
            repo.set_user_on_duty(conn, int(user["engineer_id"]), True)
    if user is None:
        return HTMLResponse(
            views.login_html("Неверный логин или пароль", safe_next(next)),
            status_code=401,
        )
    request.session.clear()
    request.session.update(auth.login_to_session(user))
    return RedirectResponse(safe_next(next), status_code=303)


@router.get("/logout")
def logout(request: Request):
    uid = request.session.get("uid")
    if uid:
        service = request.app.state.service
        with connect(service.cfg) as conn:
            repo.set_user_on_duty(conn, int(uid), False)
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    page: int = 1,
    status: str = "all",
    alert_type: str = "all",
    series: Optional[str] = None,
    chart_series: Optional[str] = None,
):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login?next=/", status_code=303)
    service = request.app.state.service
    is_admin = auth.role_allows(user["role"], "admin")
    with connect(service.cfg) as conn:
        names = repo.fetch_series_names(conn)
        selected = (
            chart_series if chart_series in names else (names[0] if names else "")
        )
        view = alert_view(conn, names, page, status, alert_type, series)
        counts = repo.fetch_dashboard_counts(conn)
        date_range = repo.fetch_alert_date_range(conn)
        series_date_ranges = repo.fetch_alert_date_ranges(conn)
        users = repo.fetch_users(conn) if is_admin else []
    html = views.dashboard_html(
        user,
        names,
        selected,
        view["alerts"],
        counts,
        is_admin,
        can_operate=auth.role_allows(user["role"], "operator"),
        filters=view["filters"],
        page=view["page"],
        total_alerts=view["total"],
        page_size=view["page_size"],
        users=users,
        can_manage_users=is_admin,
        date_min=date_range["date_min"],
        date_max=date_range["date_max"],
        series_date_ranges=series_date_ranges,
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store, max-age=0"})


@router.get("/dashboard/partials")
def dashboard_partials(
    request: Request,
    page: int = 1,
    status: str = "all",
    alert_type: str = "all",
    series: Optional[str] = None,
    user: Dict[str, Any] = Depends(require_role("operator")),
) -> JSONResponse:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        names = repo.fetch_series_names(conn)
        view = alert_view(conn, names, page, status, alert_type, series)
        counts = repo.fetch_dashboard_counts(conn)
        date_range = repo.fetch_alert_date_range(conn)
        series_date_ranges = repo.fetch_alert_date_ranges(conn)
    can_operate = auth.role_allows(user["role"], "operator")
    return JSONResponse(
        {
            "kpis": views.kpis_html(counts),
            "alerts": views.alert_rows_html(view["alerts"], can_operate),
            "alert_count": views.alert_range_text(
                view["page"], view["total"], view["page_size"]
            ),
            "pagination": views.pagination_html(
                view["page"],
                view["total"],
                view["filters"],
                view["page_size"],
            ),
            "date_range": date_range,
            "series_date_ranges": series_date_ranges,
        }
    )


@router.get("/chart/{series_name}.png")
def chart(
    series_name: str,
    _user: Dict[str, Any] = Depends(require_role("operator")),
):
    return Response(
        content=charts.render_chart(series_name),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )
