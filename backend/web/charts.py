from __future__ import annotations

import io
import threading
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import pandas as pd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from ..core.config import load_config, risk_thresholds
from ..core.db import connect
from ..infrastructure.repository import (
    fetch_decision_window,
    fetch_latest_observation_ts,
    fetch_test_windows,
    normalize_ts,
)

_CHART_LOCK = threading.Lock()


def render_chart(series_name: str) -> bytes:
    cfg = load_config()
    path = Path(cfg["paths"]["processed"]) / f"{series_name}.csv"
    with _CHART_LOCK:
        fig = Figure(figsize=(11, 4.8), facecolor="#0f162b")
        canvas = FigureCanvasAgg(fig)
        ax1 = fig.add_subplot(2, 1, 1)
        ax2 = fig.add_subplot(2, 1, 2, sharex=ax1)
        for ax in (ax1, ax2):
            ax.set_facecolor("#0f162b")
            ax.tick_params(colors="#93a0bf", labelsize=8)
            for spine in ax.spines.values():
                spine.set_color("#273252")
            ax.grid(color="#202b4a", linewidth=0.6)
        if not path.exists():
            ax1.text(0.5, 0.5, "Нет данных. Запустите pipeline.", ha="center", va="center",
                     color="#e8ecf8", transform=ax1.transAxes, fontsize=14)
            ax1.set_xticks([])
            ax1.set_yticks([])
            buf = io.BytesIO()
            canvas.print_png(buf)
            return buf.getvalue()

        df = pd.read_csv(path, index_col=0, parse_dates=True)
        n = len(df)
        start = int(n * (cfg["split"]["train"] + cfg["split"]["validation"]))
        with connect(cfg) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT series_id, criticality, step_seconds FROM time_series WHERE name = %s",
                    (series_name,),
                )
                row = cur.fetchone()
            series_id = int(row[0]) if row else None
            criticality = int(row[1]) if row else 3
            step = int(row[2]) if row else 300
            windows = fetch_test_windows(conn, series_id) if series_id else []
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT evidence_warning, evidence_incident FROM detection_params "
                    "WHERE series_id = %s ORDER BY params_id DESC LIMIT 1",
                    (series_id,),
                )
                prow = cur.fetchone()
            thresholds = risk_thresholds(cfg, criticality)
            e_warn = float(prow[0]) if prow else thresholds["warning"]
            e_inc = float(prow[1]) if prow else thresholds["incident"]

            view = df.iloc[max(0, start - int(86400 * 2 / max(step, 1))):]
            live_end = view.index.max()
            latest_ts = fetch_latest_observation_ts(conn, series_id) if series_id else None
            if latest_ts is not None and latest_ts > live_end:
                live_end = latest_ts
            live = (
                fetch_decision_window(
                    conn,
                    series_id,
                    view.index.min().to_pydatetime(),
                    live_end.to_pydatetime(),
                )
                if series_id and len(view)
                else []
            )

        if live:
            live_df = pd.DataFrame(live)
            live_df["ts"] = live_df["ts"].map(normalize_ts)
            live_df = live_df.set_index("ts").sort_index()
            live_cols = [c for c in ("value", "evidence", "action") if c in live_df]
            base = view.drop(columns=[c for c in live_cols if c in view.columns])
            view = base.join(live_df[live_cols], how="outer").sort_index()

        ax1.plot(view.index, view["value"], color="#61a8ff", linewidth=0.9)
        for w in windows:
            ax1.axvspan(normalize_ts(w["start_ts"]), normalize_ts(w["end_ts"]),
                        color="#ff5c6c", alpha=0.12)
            ax2.axvspan(normalize_ts(w["start_ts"]), normalize_ts(w["end_ts"]),
                        color="#ff5c6c", alpha=0.12)
        alerts = view[view["action"].isin(["WARNING", "INCIDENT"])]
        colors = alerts["action"].map({"WARNING": "#ffb020", "INCIDENT": "#ff5c6c"})
        ax1.scatter(alerts.index, alerts["value"], c=colors, s=34, zorder=4)
        ax1.set_title(f"{series_name}  ·  criticality {criticality}", color="#dfe6ff",
                      fontsize=10, loc="left")

        ax2.plot(view.index, view["evidence"], color="#9aa7c7", linewidth=0.8)
        ax2.axhline(e_warn, color="#ffb020", linestyle="--", linewidth=1)
        ax2.axhline(e_inc, color="#ff5c6c", linestyle=":", linewidth=1)
        ax2.set_ylabel("-log10 p", color="#93a0bf", fontsize=8)
        ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
        fig.autofmt_xdate(rotation=0, ha="center")
        fig.tight_layout(pad=1.2)
        buf = io.BytesIO()
        canvas.print_png(buf)
        return buf.getvalue()
