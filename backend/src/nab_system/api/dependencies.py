from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

from ..core import security as auth
from ..core.db import connect
from ..infrastructure import repository as repo


def safe_next(value: str) -> str:
    return value if value.startswith("/") and not value.startswith("//") else "/"


def authorize_user(
    user: Optional[Dict[str, Any]], minimum: str
) -> Dict[str, Any]:
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not auth.role_allows(user["role"], minimum):
        raise HTTPException(status_code=403, detail="Insufficient role")
    return user


def current_user(request: Request) -> Optional[Dict[str, Any]]:
    uid = request.session.get("uid")
    if not uid:
        return None
    service = request.app.state.service
    with connect(service.cfg) as conn:
        user = repo.fetch_user_by_id(conn, int(uid))
        if user and user.get("is_active") and not user.get("is_on_duty"):
            repo.set_user_on_duty(conn, int(uid), True)
            user["is_on_duty"] = True
    if not user or not user.get("is_active"):
        request.session.clear()
        return None
    user.pop("password_hash", None)
    return user


def require_role(minimum: str):
    def dependency(request: Request) -> Dict[str, Any]:
        return authorize_user(current_user(request), minimum)

    return dependency
