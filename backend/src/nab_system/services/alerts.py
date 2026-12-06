from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..infrastructure import repository as repo

ALERT_PAGE_SIZE = 10


def alert_view(
    conn,
    names: List[str],
    page: int,
    status: str,
    alert_type: str,
    series: Optional[str],
) -> Dict[str, Any]:
    status = status if status in ("ACTIVE",) + repo.ALERT_STATUSES else "all"
    alert_type = alert_type if alert_type in repo.ALERT_TYPES else "all"
    series_filter = series if series in names else "all"
    filters = {
        "status": status,
        "alert_type": alert_type,
        "series": series_filter,
    }
    total = repo.count_alerts(
        conn,
        status=None if status == "all" else status,
        alert_type=None if alert_type == "all" else alert_type,
        series=None if series_filter == "all" else series_filter,
    )
    pages = max(1, (total + ALERT_PAGE_SIZE - 1) // ALERT_PAGE_SIZE)
    page = min(max(1, int(page)), pages)
    alerts = repo.fetch_alerts_page(
        conn,
        limit=ALERT_PAGE_SIZE,
        offset=(page - 1) * ALERT_PAGE_SIZE,
        status=None if status == "all" else status,
        alert_type=None if alert_type == "all" else alert_type,
        series=None if series_filter == "all" else series_filter,
    )
    return {
        "alerts": alerts,
        "filters": filters,
        "page": page,
        "pages": pages,
        "total": total,
        "page_size": ALERT_PAGE_SIZE,
    }
