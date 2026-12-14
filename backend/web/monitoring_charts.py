"""Trend chart of monitoring snapshots (PNG, same style as the series chart)."""
from __future__ import annotations

import io
import threading
from typing import Any, Dict, List, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import pandas as pd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

_LOCK = threading.Lock()
BG, GRID, TICK, TEXT = "#0f162b", "#202b4a", "#93a0bf", "#e8ecf8"
WARN, ALERT = "#ffb020", "#ff5c6c"

PANELS = (
    ("e2e_p95_ms", "Сквозная задержка p95, мс", "e2e_p95_ms", 1.0),
    ("latency_p95_ms", "Задержка решения p95, мс", "latency_p95_ms", 1.0),
    ("gap_ratio", "Пропуски, %", "gap_ratio", 100.0),
    ("alerts_window", "Тревог за окно", "alerts_window", 1.0),
    ("psi_value", "Дрейф данных: PSI value", "psi_value", 1.0),
    ("psi_evidence", "Дрейф оценки: PSI evidence", "psi_evidence", 1.0),
)


def _frame(snapshots: Sequence[Dict[str, Any]]) -> pd.DataFrame:
    # Same scope as the tiles: once the stream runs, batch series would only
    # add flat lines that are not part of production.
    if any(snap.get("mode") == "live" for snap in snapshots):
        snapshots = [snap for snap in snapshots if snap.get("mode") == "live"]
    records: List[Dict[str, Any]] = []
    for snap in snapshots:
        metrics = snap.get("metrics") or {}
        row = {"taken_at": pd.Timestamp(snap["taken_at"]).tz_convert(None)
               if pd.Timestamp(snap["taken_at"]).tz is not None else pd.Timestamp(snap["taken_at"]),
               "series": snap["series_name"]}
        for key, *_ in PANELS:
            row[key] = metrics.get(key)
        records.append(row)
    return pd.DataFrame.from_records(records)


def render_trends(snapshots: Sequence[Dict[str, Any]], thresholds: Dict[str, Dict[str, float]]) -> bytes:
    with _LOCK:
        fig = Figure(figsize=(12, 6.2), facecolor=BG)
        canvas = FigureCanvasAgg(fig)
        axes = [fig.add_subplot(2, 3, i + 1) for i in range(len(PANELS))]
        for ax in axes:
            ax.set_facecolor(BG)
            ax.tick_params(colors=TICK, labelsize=8)
            for spine in ax.spines.values():
                spine.set_color("#273252")
            ax.grid(color=GRID, linewidth=0.6)
        frame = _frame(snapshots)
        if frame.empty:
            axes[0].text(
                0.5, 0.5, "Снимков пока нет: их пишет сервис stream",
                ha="center", va="center", color=TEXT, transform=fig.transFigure, fontsize=13,
            )
            for ax in axes:
                ax.set_xticks([])
                ax.set_yticks([])
        else:
            for ax, (key, title, rule_key, scale) in zip(axes, PANELS):
                ax.set_title(title, color=TEXT, fontsize=10, loc="left")
                for name, group in frame.groupby("series"):
                    values = pd.to_numeric(group[key], errors="coerce") * scale
                    if values.notna().any():
                        ax.plot(group["taken_at"], values, linewidth=1.3, label=name)
                rule = thresholds.get(rule_key)
                if rule:
                    ax.axhline(float(rule["warn"]) * scale, color=WARN, linestyle="--", linewidth=0.9)
                    ax.axhline(float(rule["alert"]) * scale, color=ALERT, linestyle="--", linewidth=0.9)
                ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
            legend: Dict[str, Any] = {}
            for ax in axes:
                for handle, label in zip(*ax.get_legend_handles_labels()):
                    legend.setdefault(label, handle)
            handles, labels = list(legend.values()), list(legend)
            if handles:
                fig.legend(
                    handles, labels, loc="lower center", ncol=min(5, len(labels)),
                    fontsize=8, frameon=False, labelcolor=TEXT,
                )
        fig.tight_layout(rect=(0, 0.06, 1, 1))
        buf = io.BytesIO()
        canvas.print_png(buf)
        return buf.getvalue()
