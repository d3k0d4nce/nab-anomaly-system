from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.db import connect
from ...infrastructure import repository as repo
from ..dependencies import require_role
from ..schemas import AlertCheckRequest, AlertCloseRequest

router = APIRouter()


@router.get("/alerts")
def alerts(
    request: Request,
    limit: int = 50,
    status: Optional[str] = None,
    alert_type: Optional[str] = None,
    series: Optional[str] = None,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> List[Dict[str, Any]]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        if status or alert_type or series:
            return repo.fetch_alerts_page(
                conn, limit=limit, status=status, alert_type=alert_type, series=series
            )
        return repo.fetch_alerts(conn, limit=limit)


@router.get("/alerts/{alert_id}")
def alert_detail(
    request: Request,
    alert_id: int,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        alert = repo.fetch_alert(conn, alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail="Alert not found")
        return {"alert": alert, "logs": repo.fetch_alert_logs(conn, alert_id)}


@router.post("/alerts/{alert_id}/ack")
def ack_alert(
    request: Request,
    alert_id: int,
    user: Dict[str, Any] = Depends(require_role("operator")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        alert = repo.fetch_alert(conn, alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail="Alert not found")
        if alert["status"] == "CLOSED":
            raise HTTPException(status_code=409, detail="Alert already closed")
        repo.update_alert_status(
            conn, alert_id, "ACKNOWLEDGED", int(user["engineer_id"])
        )
        repo.insert_log(
            conn,
            alert.get("observation_id"),
            alert_id,
            "ACK",
            f"{user.get('full_name') or user.get('login')} взял алерт в работу",
        )
        return repo.fetch_alert(conn, alert_id) or {}


@router.post("/alerts/{alert_id}/check")
def check_alert(
    request: Request,
    alert_id: int,
    req: AlertCheckRequest,
    user: Dict[str, Any] = Depends(require_role("operator")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        alert = repo.fetch_alert(conn, alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail="Alert not found")
        if alert["status"] == "CLOSED":
            raise HTTPException(status_code=409, detail="Alert already closed")
        verdict = "confirmed" if req.is_real_fault else "false_alarm"
        repo.upsert_check_result(
            conn,
            alert_id,
            int(user["engineer_id"]),
            bool(req.is_real_fault),
            verdict,
            req.comment.strip() or None,
        )
        repo.update_alert_status(
            conn,
            alert_id,
            "ACKNOWLEDGED" if req.is_real_fault else "CLOSED",
            int(user["engineer_id"]),
        )
        who = user.get("full_name") or user.get("login")
        detail = f": {req.comment.strip()}" if req.comment.strip() else ""
        repo.insert_log(
            conn,
            alert.get("observation_id"),
            alert_id,
            "CHECK",
            f"{who} зафиксировал {verdict}{detail}",
        )
        if req.is_real_fault:
            diagnosis = (
                req.diagnostics.strip() or "Требуется диагностика и устранение"
            )
            repo.insert_log(
                conn,
                alert.get("observation_id"),
                alert_id,
                "DIAGNOSIS",
                diagnosis,
            )
        return {
            "alert": repo.fetch_alert(conn, alert_id),
            "check": repo.fetch_check_result(conn, alert_id),
            "stats": repo.fetch_operational_stats(conn),
        }


@router.post("/alerts/{alert_id}/close")
def close_alert(
    request: Request,
    alert_id: int,
    req: AlertCloseRequest,
    user: Dict[str, Any] = Depends(require_role("operator")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        alert = repo.fetch_alert(conn, alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail="Alert not found")
        if alert["status"] != "CLOSED":
            repo.update_alert_status(
                conn, alert_id, "CLOSED", int(user["engineer_id"])
            )
            who = user.get("full_name") or user.get("login")
            detail = f": {req.comment.strip()}" if req.comment.strip() else ""
            repo.insert_log(
                conn,
                alert.get("observation_id"),
                alert_id,
                "CLOSE",
                f"{who} закрыл алерт{detail}",
            )
        return {
            "alert": repo.fetch_alert(conn, alert_id),
            "stats": repo.fetch_operational_stats(conn),
        }
