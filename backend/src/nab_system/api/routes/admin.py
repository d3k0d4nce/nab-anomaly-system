from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.db import connect
from ...infrastructure import repository as repo
from ..dependencies import require_role
from ..schemas import CreateOperatorRequest, ObserveRequest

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
