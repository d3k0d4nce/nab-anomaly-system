from __future__ import annotations

import threading
from datetime import datetime
from typing import Any, Dict, Optional, Sequence

from ..analytics.sandbox import run_stage5


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class SandboxRunner:
    """Single background sandbox run shared by all admin sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict[str, Any] = {
            "status": "idle",
            "started_at": None,
            "finished_at": None,
            "progress_done": 0,
            "progress_total": 0,
            "message": "Готов к запуску",
            "error": None,
            "report": None,
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _update(self, **values: Any) -> None:
        with self._lock:
            self._state.update(values)

    def _progress(self, done: int, total: int) -> None:
        self._update(
            progress_done=int(done),
            progress_total=int(total),
            message=f"Выполнено {int(done)} из {int(total)} прогонов",
        )

    def _run(
        self,
        cfg_path: Optional[str],
        series_name: Optional[str],
        scenarios: Optional[Sequence[str]],
    ) -> None:
        try:
            payload = run_stage5(
                cfg_path=cfg_path,
                series_name=series_name,
                scenarios=scenarios,
                progress=self._progress,
            )
        except Exception as exc:  # noqa: BLE001 - surface the error to the admin
            self._update(
                status="error",
                finished_at=_now(),
                message="Ошибка запуска песочницы",
                error=str(exc),
            )
            return
        total = int(payload["aggregate"]["trials"])
        self._update(
            status="done",
            finished_at=_now(),
            progress_done=total,
            progress_total=total,
            message=f"Готово: {total} прогонов",
            error=None,
            report=payload,
        )

    def start(
        self,
        cfg_path: Optional[str] = None,
        series_name: Optional[str] = None,
        scenarios: Optional[Sequence[str]] = None,
    ) -> bool:
        with self._lock:
            if self._state["status"] == "running":
                return False
            self._state = {
                "status": "running",
                "started_at": _now(),
                "finished_at": None,
                "progress_done": 0,
                "progress_total": 0,
                "message": "Запуск песочницы…",
                "error": None,
                "report": None,
            }
            self._thread = threading.Thread(
                target=self._run,
                args=(cfg_path, series_name, scenarios),
                name="sandbox-runner",
                daemon=True,
            )
            self._thread.start()
            return True
