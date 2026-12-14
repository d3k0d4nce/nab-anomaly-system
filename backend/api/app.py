from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from ..core import security as auth
from ..services.replay import ReplayService
from ..services.sandbox_runner import SandboxRunner
from ..web.templates import FRONTEND_DIR
from .routes import admin, alerts, monitoring, pages, reports, sandbox, system


def create_app(cfg_path: Optional[str] = None) -> FastAPI:
    app = FastAPI(title="NAB Anomaly Detection Service", version="1.2.0")
    app.add_middleware(
        SessionMiddleware,
        secret_key=auth.session_secret(),
        max_age=8 * 3600,
        same_site="lax",
        https_only=auth.cookie_secure(),
    )
    app.state.cfg_path = cfg_path
    app.state.service = ReplayService(cfg_path)
    app.state.sandbox_runner = SandboxRunner()
    app.mount(
        "/static",
        StaticFiles(directory=str(FRONTEND_DIR / "static")),
        name="static",
    )
    app.include_router(pages.router)
    app.include_router(alerts.router)
    app.include_router(admin.router)
    app.include_router(reports.router)
    app.include_router(system.router)
    app.include_router(monitoring.router)
    app.include_router(sandbox.router)
    return app
