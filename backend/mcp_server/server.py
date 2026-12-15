from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .client import NabClient

mcp = FastMCP(
    "nab-anomaly",
    instructions=(
        "Anomaly detection service for NAB time series. Alerts move "
        "OPEN -> ACKNOWLEDGED -> CLOSED. Before acting on an alert, read it "
        "with get_alert. Actions are written to the alert log under the "
        "MCP user's name."
    ),
)

_client: Optional[NabClient] = None

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)


def client() -> NabClient:
    global _client
    if _client is None:
        _client = NabClient.from_env()
    return _client


@mcp.tool(annotations=READ)
def list_series() -> List[str]:
    """Names of the monitored time series."""
    return client().get("/series")


@mcp.tool(annotations=READ)
def list_alerts(
    limit: int = 20,
    status: Optional[Literal["ACTIVE", "OPEN", "ACKNOWLEDGED", "CLOSED"]] = None,
    alert_type: Optional[Literal["WARNING", "INCIDENT"]] = None,
    series: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Recent alerts, newest first. status=ACTIVE means OPEN or ACKNOWLEDGED."""
    return client().get(
        "/alerts", limit=limit, status=status, alert_type=alert_type, series=series
    )


@mcp.tool(annotations=READ)
def get_alert(alert_id: int) -> Dict[str, Any]:
    """One alert with its check result and full action log."""
    return client().get(f"/alerts/{alert_id}")


@mcp.tool(annotations=READ)
def operational_stats() -> Dict[str, Any]:
    """Alert counts by status/type and reaction times of duty engineers."""
    return client().get("/stats/operational")


@mcp.tool(annotations=READ)
def quality_stats(limit: int = 50) -> List[Dict[str, Any]]:
    """Detector quality per series and model version (precision, recall, FP rate, latency)."""
    return client().get("/stats", limit=limit)


@mcp.tool(annotations=READ)
def monitoring_summary() -> Dict[str, Any]:
    """Live monitoring: latency, freshness, gaps, alert rate, data/score drift with WARN/ALERT status."""
    return client().get("/monitoring/summary")


@mcp.tool(annotations=READ)
def model_versions(limit: int = 20) -> List[Dict[str, Any]]:
    """Registered model versions; the active one is flagged."""
    return client().get("/versions", limit=limit)


@mcp.tool(annotations=WRITE)
def acknowledge_alert(alert_id: int) -> Dict[str, Any]:
    """Take an alert into work (status ACKNOWLEDGED)."""
    return client().post(f"/alerts/{alert_id}/ack")


@mcp.tool(annotations=WRITE)
def check_alert(
    alert_id: int, is_real_fault: bool, comment: str = "", diagnostics: str = ""
) -> Dict[str, Any]:
    """Record the verdict for an alert.

    is_real_fault=True keeps it ACKNOWLEDGED and logs the diagnostics;
    False marks it a false alarm and closes it.
    """
    return client().post(
        f"/alerts/{alert_id}/check",
        {"is_real_fault": is_real_fault, "comment": comment, "diagnostics": diagnostics},
    )


@mcp.tool(annotations=WRITE)
def close_alert(alert_id: int, comment: str = "") -> Dict[str, Any]:
    """Close an alert (no-op if already closed)."""
    return client().post(f"/alerts/{alert_id}/close", {"comment": comment})


def main() -> None:
    mcp.run()
