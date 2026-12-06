from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ...core.db import connect
from ...services import reports
from ..dependencies import require_role

router = APIRouter()


@router.get("/reports/alerts.csv")
def alerts_csv_report(
    request: Request,
    status: str = "all",
    alert_type: str = "all",
    series: Optional[str] = None,
    date_from: str = "",
    date_to: str = "",
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> Response:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        payload = reports.csv_report(
            conn, status, alert_type, series, date_from, date_to
        )
    return Response(
        content=payload,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="alerts.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/reports/alerts.pdf")
def alerts_pdf_report(
    request: Request,
    status: str = "all",
    alert_type: str = "all",
    series: Optional[str] = None,
    date_from: str = "",
    date_to: str = "",
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> Response:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        payload = reports.pdf_report(
            conn, service.cfg, status, alert_type, series, date_from, date_to
        )
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="alerts.pdf"',
            "Cache-Control": "no-store",
        },
    )
