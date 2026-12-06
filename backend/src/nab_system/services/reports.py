from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from fastapi import HTTPException

from ..infrastructure import export, jasper_reports
from ..infrastructure import repository as repo

LOG = logging.getLogger(__name__)


def parse_report_date(value: str, field: str) -> Optional[date]:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"{field} должна быть в формате YYYY-MM-DD"
        ) from exc


def report_period(date_from: str, date_to: str) -> Tuple[Optional[date], Optional[date]]:
    start = parse_report_date(date_from, "Дата начала")
    end = parse_report_date(date_to, "Дата окончания")
    if start is not None and end is not None and start > end:
        raise HTTPException(
            status_code=400, detail="Дата начала не может быть позже даты окончания"
        )
    return start, end


def require_report_data(has_data: bool) -> None:
    if not has_data:
        raise HTTPException(
            status_code=404,
            detail="Нет данных для отчёта за выбранный период",
        )


def period_label(start: Optional[date], end: Optional[date]) -> str:
    if start is not None and end is not None:
        return f"{start.isoformat()} — {end.isoformat()}"
    if start is not None:
        return f"с {start.isoformat()}"
    if end is not None:
        return f"по {end.isoformat()}"
    return "весь интервал"


def report_subtitle(
    total: int,
    status: str,
    alert_type: str,
    series: Optional[str],
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> str:
    filters = []
    if status and status != "all":
        filters.append(f"статус={status}")
    if alert_type and alert_type != "all":
        filters.append(f"тип={alert_type}")
    if series and series != "all":
        filters.append(f"ряд={series}")
    return " · ".join(
        [
            f"Период: {period_label(start, end)}",
            f"Строк: {total}",
            "Фильтр: " + (", ".join(filters) if filters else "все"),
            "Сформировано: " + pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
        ]
    )


def alert_filters(
    status: str, alert_type: str, series: Optional[str]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    return (
        None if status == "all" else status,
        None if alert_type == "all" else alert_type,
        None if not series or series == "all" else series,
    )


def alert_report_rows(
    conn,
    status: Optional[str],
    alert_type: Optional[str],
    series: Optional[str],
    start: Optional[date],
    end: Optional[date],
) -> List[Dict[str, Any]]:
    return repo.fetch_alerts_page(
        conn,
        limit=5000,
        offset=0,
        status=status,
        alert_type=alert_type,
        series=series,
        date_from=start,
        date_to=end,
    )


def csv_report(
    conn,
    status: str,
    alert_type: str,
    series: Optional[str],
    date_from: str = "",
    date_to: str = "",
) -> bytes:
    start, end = report_period(date_from, date_to)
    status_f, type_f, series_f = alert_filters(status, alert_type, series)
    rows = alert_report_rows(conn, status_f, type_f, series_f, start, end)
    require_report_data(bool(rows))
    return export.alerts_csv(rows)


def pdf_report(
    conn,
    cfg: Dict[str, Any],
    status: str,
    alert_type: str,
    series: Optional[str],
    date_from: str = "",
    date_to: str = "",
) -> bytes:
    start, end = report_period(date_from, date_to)
    status_f, type_f, series_f = alert_filters(status, alert_type, series)
    total = repo.count_alerts(
        conn,
        status=status_f,
        alert_type=type_f,
        series=series_f,
        date_from=start,
        date_to=end,
    )
    require_report_data(total > 0)
    subtitle = report_subtitle(total, status, alert_type, series, start, end)
    try:
        return jasper_reports.alerts_report(
            cfg,
            period_label=subtitle,
            date_from=start.isoformat() if start else "",
            date_to=end.isoformat() if end else "",
            series=series_f or "",
            status=status_f or "",
            alert_type=type_f or "",
            formats=["pdf"],
        )["pdf"]
    except Exception:
        LOG.exception("JasperReports alerts PDF failed, using fallback")
        rows = alert_report_rows(conn, status_f, type_f, series_f, start, end)
        return export.alerts_pdf(rows, subtitle)
