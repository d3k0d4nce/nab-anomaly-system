from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping

LOG = logging.getLogger(__name__)

_TEMPLATE_DIR = Path(__file__).resolve().parent / "jasper"
_CACHE_DIR = Path(tempfile.gettempdir()) / "nab_jasper_reports"
_LOCK = threading.Lock()
_JVM_READY = False


def _ensure_jvm() -> None:
    global _JVM_READY
    if _JVM_READY:
        return
    import jpype
    import pyreportjasper

    if not jpype.isJVMStarted():
        libs = Path(pyreportjasper.__file__).resolve().parent / "libs"
        classpath = [str(libs / "*"), str(libs / "jdbc" / "*")]
        jpype.startJVM(
            jpype.getDefaultJVMPath(),
            "-Xmx512M",
            "-Djava.awt.headless=true",
            classpath=classpath,
        )
    _JVM_READY = True


def _db_connection(cfg: Dict[str, Any]) -> Dict[str, str]:
    db = cfg["database"]
    return {
        "driver": "postgres",
        "jdbc_driver": "org.postgresql.Driver",
        "host": str(db["host"]),
        "port": str(db["port"]),
        "database": str(db["dbname"]),
        "username": str(db["user"]),
        "password": str(db.get("password") or ""),
    }


def _compiled_template(name: str) -> Path:
    from pyreportjasper import PyReportJasper

    source = _TEMPLATE_DIR / f"{name}.jrxml"
    if not source.exists():
        raise FileNotFoundError(f"JasperReports template not found: {source}")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = _CACHE_DIR / f"{name}-{digest}.jrxml"
    jasper = target.with_suffix(".jasper")
    if jasper.exists():
        return target

    shutil.copyfile(source, target)
    jar = PyReportJasper()
    jar.config(
        input_file=str(target),
        output_file=str(target.with_suffix("")),
        output_formats=["pdf"],
    )
    jar.compile(write_jasper=True)
    LOG.info("Compiled JasperReports template %s", target.name)
    return target


def _render(
    cfg: Dict[str, Any],
    template: str,
    parameters: Mapping[str, str],
    formats: Iterable[str],
) -> Dict[str, bytes]:
    from pyreportjasper import PyReportJasper

    _ensure_jvm()
    formats = list(formats)
    with _LOCK:
        compiled = _compiled_template(template)
        with tempfile.TemporaryDirectory(prefix="nab-jasper-") as tmp:
            base = Path(tmp) / "report"
            jar = PyReportJasper()
            jar.config(
                input_file=str(compiled),
                output_file=str(base),
                output_formats=formats,
                parameters=dict(parameters),
                db_connection=_db_connection(cfg),
                locale="ru_RU",
            )
            jar.process_report()
            return {
                fmt: base.with_suffix(f".{fmt}").read_bytes()
                for fmt in formats
            }


def _params(
    period_label: str,
    date_from: str,
    date_to: str,
    series: str = "",
    status: str = "",
    alert_type: str = "",
) -> Dict[str, str]:
    return {
        "date_from": date_from or "",
        "date_to": date_to or "",
        "series": series or "",
        "status": status or "",
        "alert_type": alert_type or "",
        "period_label": period_label,
    }


def alerts_report(
    cfg: Dict[str, Any],
    *,
    period_label: str,
    date_from: str,
    date_to: str,
    series: str = "",
    status: str = "",
    alert_type: str = "",
    formats: Iterable[str] = ("pdf",),
) -> Dict[str, bytes]:
    parameters = _params(
        period_label, date_from, date_to, series, status, alert_type
    )
    return _render(cfg, "alerts_report", parameters, formats)
