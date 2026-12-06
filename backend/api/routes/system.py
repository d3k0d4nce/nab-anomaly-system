from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Request

from ...core.db import connect
from ...infrastructure import repository as repo
from ..dependencies import require_role

router = APIRouter()


@router.get("/health")
def health(request: Request) -> Dict[str, Any]:
    service = request.app.state.service
    return {
        "status": "ok",
        "series_loaded": len(service.runtimes),
        "auth": "session",
    }


@router.get("/me")
def me(user: Dict[str, Any] = Depends(require_role("operator"))) -> Dict[str, Any]:
    return user


@router.get("/series")
def series(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> List[str]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        return repo.fetch_series_names(conn)


@router.get("/stats")
def stats(
    request: Request,
    limit: int = 100,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> List[Dict[str, Any]]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        return repo.fetch_quality_stats(conn, limit=limit)


@router.get("/stats/operational")
def operational_stats(
    request: Request,
    _user: Dict[str, Any] = Depends(require_role("operator")),
) -> Dict[str, Any]:
    service = request.app.state.service
    with connect(service.cfg) as conn:
        return repo.fetch_operational_stats(conn)
