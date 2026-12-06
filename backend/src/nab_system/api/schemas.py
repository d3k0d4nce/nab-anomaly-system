from __future__ import annotations

from pydantic import BaseModel


class ObserveRequest(BaseModel):
    series: str
    timestamp: str
    value: float


class CreateOperatorRequest(BaseModel):
    full_name: str
    login: str
    password: str
    contact: str = ""


class UserActiveRequest(BaseModel):
    is_active: bool


class AlertCheckRequest(BaseModel):
    is_real_fault: bool
    comment: str = ""
    diagnostics: str = ""


class AlertCloseRequest(BaseModel):
    comment: str = ""
