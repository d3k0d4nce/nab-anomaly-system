from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.db import connect
from ...infrastructure import repository as repo
from ..dependencies import require_role
from ..schemas import CreateOperatorRequest, ObserveRequest, UserActiveRequest

router = APIRouter()


@router.get("/users")
def users(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> List[Dict[str, Any]]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        return repo.fetch_users(conn)


@router.post("/users")
def create_operator(
    request: Request,
    req: CreateOperatorRequest,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    service = request.app.state.service
    try:
        return service.create_operator(
            req.full_name, req.login, req.password, req.contact
        )
    except ValueError as exc:
        status = 409 if "уже существует" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.patch("/users/{engineer_id}/active")
def set_user_active(
    request: Request,
    engineer_id: int,
    req: UserActiveRequest,
    user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    if engineer_id == int(user["engineer_id"]):
        raise HTTPException(
            status_code=409, detail="Нельзя изменить активность своей учётной записи"
        )
    service = request.app.state.service
    with connect(service.cfg) as conn:
        target = repo.fetch_user_by_id(conn, engineer_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        updated = repo.set_user_active(conn, engineer_id, req.is_active)
    return updated or {}


@router.delete("/users/{engineer_id}")
def delete_user(
    request: Request,
    engineer_id: int,
    user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    if engineer_id == int(user["engineer_id"]):
        raise HTTPException(
            status_code=409, detail="Нельзя удалить свою учётную запись"
        )
    service = request.app.state.service
    with connect(service.cfg) as conn:
        if not repo.delete_user(conn, engineer_id):
            raise HTTPException(status_code=404, detail="Пользователь не найден")
    return {"deleted": True, "engineer_id": engineer_id}


@router.post("/observe")
def observe(
    request: Request,
    req: ObserveRequest,
    _user: Dict[str, Any] = Depends(require_role("admin")),
) -> Dict[str, Any]:
    service = request.app.state.service
    try:
        return service.process_point(
            req.series, pd.Timestamp(req.timestamp), float(req.value), persist=True
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        status = 409 if "уже обработано" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
