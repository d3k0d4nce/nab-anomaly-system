"""Operational monitoring: latency, gaps, alert volume and distribution drift.

Every metric is computed over the last `window_days` of data of a series:
the live stream when it has produced points, otherwise the offline test
split (batch mode). Thresholds live in `config.yaml::monitoring`.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd

from ..analytics.drift import ks, psi
from ..infrastructure import repository as repo

OK, WARN, ALERT, UNKNOWN = "ok", "warn", "alert", "unknown"
_RANK = {UNKNOWN: 0, OK: 1, WARN: 2, ALERT: 3}

MONITORS = {
    "latency": "задержка решения",
    "e2e": "сквозная задержка",
    "freshness": "свежесть потока",
    "gaps": "пропуски",
    "alerts": "число тревог",
    "drift": "дрейф распределения",
}

DEFAULTS: Dict[str, Any] = {
    "window_days": 1.0,
    "drift_min_points": 24,
    "snapshot_seconds": 15,
    "snapshot_keep_hours": 48,
    "chart_minutes": 60,
    "thresholds": {
        "latency_p95_ms": {"warn": 250, "alert": 1000},
        "e2e_p95_ms": {"warn": 500, "alert": 2000},
        "freshness_s": {"warn": 30, "alert": 120},
        "gap_ratio": {"warn": 0.02, "alert": 0.10},
        "alerts_window": {"warn": 2, "alert": 4},
        # Data drift: standard PSI bands.
        "psi_value": {"warn": 0.10, "alert": 0.25},
        # Score drift: evidence is a max of rolling features and strongly
        # autocorrelated, so one day of it has a PSI noise floor of ~0.1-0.2
        # on stable series; standard bands would page on noise.
        "psi_evidence": {"warn": 0.25, "alert": 0.50},
    },
}


def settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    user = cfg.get("monitoring") or {}
    out = {**DEFAULTS, **{k: v for k, v in user.items() if k != "thresholds"}}
    out["thresholds"] = {
        name: {**rule, **(user.get("thresholds") or {}).get(name, {})}
        for name, rule in DEFAULTS["thresholds"].items()
    }
    return out


def level(value: Optional[float], rule: Dict[str, float]) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return UNKNOWN
    if value >= float(rule["alert"]):
        return ALERT
    if value >= float(rule["warn"]):
        return WARN
    return OK


def worst(levels: Iterable[str]) -> str:
    return max(levels, key=lambda lv: _RANK.get(lv, 0), default=UNKNOWN)


def _percentile(values: Sequence[float], q: float) -> Optional[float]:
    return float(np.percentile(values, q)) if len(values) else None


def _round(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def window_metrics(
    rows: Sequence[Dict[str, Any]],
    step_seconds: int,
    refs: Dict[str, Dict[str, Any]],
    now: Optional[datetime],
    mode: str,
    cfg_monitoring: Dict[str, Any],
    e2e_p95_ms: Optional[float] = None,
    window_points: int = 0,
) -> Dict[str, Any]:
    th = cfg_monitoring["thresholds"]
    min_points = int(cfg_monitoring["drift_min_points"])
    # The reference spans whole days: a partial-day window compares part of
    # the daily cycle with all of it and reports seasonality as drift.
    window_full = len(rows) >= int(window_points)
    out: Dict[str, Any] = {
        "mode": mode,
        "points": len(rows),
        "data_from": None,
        "data_to": None,
        "latency_p50_ms": None,
        "latency_p95_ms": None,
        "latency_max_ms": None,
        "e2e_p95_ms": _round(e2e_p95_ms, 1),
        "freshness_s": None,
        "expected_points": 0,
        "gaps": 0,
        "gap_ratio": None,
        "max_gap_steps": 0,
        "warnings": 0,
        "incidents": 0,
        "alerts_window": None,
        "psi_value": None,
        "psi_evidence": None,
        "ks_value": None,
        "ks_value_p": None,
        "ks_evidence": None,
        "ks_evidence_p": None,
        "drift_score": None,
        "model_version": None,
        "window_full": None,
    }
    if rows:
        out["window_full"] = window_full
        ts = pd.DatetimeIndex([repo.normalize_ts(r["ts"]) for r in rows])
        out["data_from"] = ts[0].isoformat()
        out["data_to"] = ts[-1].isoformat()
        expected = int(round((ts[-1] - ts[0]).total_seconds() / step_seconds)) + 1
        missing_slots = max(0, expected - len(rows))
        null_values = sum(1 for r in rows if r.get("value") is None)
        imputed = sum(1 for r in rows if r.get("is_imputed"))
        gaps = missing_slots + null_values + imputed
        # Longest run of grid slots without a real value: dropped points
        # (time jumps) and NULL/imputed rows of the regular batch grid alike.
        slot = np.rint((ts.asi8 - ts.asi8[0]) / 1e9 / step_seconds).astype(int)
        real = np.array([r.get("value") is not None and not r.get("is_imputed") for r in rows])
        bounds = np.concatenate([[-1], np.unique(slot[real]), [expected]])
        out.update(
            expected_points=expected,
            gaps=int(gaps),
            gap_ratio=_round(gaps / expected if expected else 0.0),
            max_gap_steps=int(np.max(np.diff(bounds) - 1)),
        )

        latencies = [float(r["latency_ms"]) for r in rows if r.get("latency_ms") is not None]
        out["latency_p50_ms"] = _round(_percentile(latencies, 50), 1)
        out["latency_p95_ms"] = _round(_percentile(latencies, 95), 1)
        out["latency_max_ms"] = _round(max(latencies), 1) if latencies else None

        decided = [r for r in rows if r.get("action")]
        out["warnings"] = sum(1 for r in decided if r["action"] == "WARNING")
        out["incidents"] = sum(1 for r in decided if r["action"] == "INCIDENT")
        out["alerts_window"] = out["warnings"] + out["incidents"] if decided else None
        last_decided = [r["decided_at"] for r in decided if r.get("decided_at") is not None]
        if mode == "live" and last_decided and now is not None:
            out["freshness_s"] = _round(max(0.0, (now - max(last_decided)).total_seconds()), 1)
        versions = [r["model_version"] for r in decided if r.get("model_version")]
        out["model_version"] = versions[-1] if versions else None

        observed = [r for r in rows if r.get("value") is not None and not r.get("is_imputed")]
        values = [float(r["value"]) for r in observed]
        # Same filter as the reference: no evidence for points without data.
        evidence = [float(r["evidence"]) for r in observed if r.get("evidence") is not None]
        for signal, sample in (("value", values), ("evidence", evidence)):
            ref = refs.get(signal)
            if ref is None or not window_full or len(sample) < min_points:
                continue
            out[f"psi_{signal}"] = _round(psi(ref, sample))
            test = ks(ref, sample)
            if test is not None:
                out[f"ks_{signal}"] = _round(test["statistic"])
                out[f"ks_{signal}_p"] = float(f"{test['pvalue']:.3g}")
        # PSI relative to its own alert threshold: ranks series across signals.
        ratios = [
            out[f"psi_{sig}"] / float(th[f"psi_{sig}"]["alert"])
            for sig in ("value", "evidence")
            if out[f"psi_{sig}"] is not None
        ]
        out["drift_score"] = _round(max(ratios)) if ratios else None

    statuses = {
        "latency": level(out["latency_p95_ms"], th["latency_p95_ms"]),
        "e2e": level(out["e2e_p95_ms"], th["e2e_p95_ms"]) if mode == "live" else UNKNOWN,
        "freshness": level(out["freshness_s"], th["freshness_s"]) if mode == "live" else UNKNOWN,
        "gaps": level(out["gap_ratio"], th["gap_ratio"]),
        "alerts": level(out["alerts_window"], th["alerts_window"]),
        "drift": worst(
            [level(out["psi_value"], th["psi_value"]), level(out["psi_evidence"], th["psi_evidence"])]
        ),
    }
    out["statuses"] = statuses
    out["status"] = worst(statuses.values())
    return out


def stream_summary(
    states: Dict[str, Dict[str, Any]], now: Optional[datetime], points_last_minute: int, cfg_monitoring: Dict[str, Any]
) -> Dict[str, Any]:
    th = cfg_monitoring["thresholds"]["freshness_s"]
    ages = [
        (now - s["heartbeat_at"]).total_seconds()
        for s in states.values()
        if s.get("heartbeat_at") is not None and now is not None
    ]
    age = min(ages) if ages else None
    running = age is not None and age < float(th["alert"])
    paused = bool(states) and all(s.get("paused") for s in states.values())
    if not states:
        state, status = "не запускался", UNKNOWN
    elif not running:
        state, status = "остановлен", ALERT
    elif paused:
        state, status = "на паузе", WARN
    else:
        state, status = "работает", level(age, th)
    return {
        "state": state,
        "status": status,
        "running": running,
        "paused": paused,
        "series": len(states),
        "heartbeat_age_s": _round(age, 1),
        "points_per_minute": int(points_last_minute),
        "emitted": int(sum(int(s.get("emitted") or 0) for s in states.values())),
        "dropped": int(sum(int(s.get("dropped") or 0) for s in states.values())),
        "loops": {name: int(s.get("loop_no") or 0) for name, s in states.items()},
    }


def current_replay_loop(
    rows: List[Dict[str, Any]], test_start: Any, shift_seconds: Optional[int]
) -> List[Dict[str, Any]]:
    """Drop rows of earlier replay loops from a live window.

    Each loop replays the test segment shifted by whole weeks, and the segment
    is shorter than a week, so consecutive loops are separated by a hole in
    time. A window spanning it would report the hole as lost points and mix
    two unrelated stretches of the series in one drift sample.
    """
    if test_start is None or not shift_seconds:
        return rows
    start = pd.Timestamp(test_start) + pd.Timedelta(seconds=int(shift_seconds))
    return [r for r in rows if pd.Timestamp(r["ts"]) >= start]


def collect(conn, cfg: Dict[str, Any]) -> Dict[str, Any]:
    s = settings(cfg)
    now = repo.fetch_db_now(conn)
    active = repo.fetch_active_model(conn)
    refs = repo.fetch_drift_references(conn, active["model_version"]) if active else {}
    states = repo.fetch_stream_states(conn)
    live_ids = repo.fetch_live_series_ids(conn)
    series_out: List[Dict[str, Any]] = []
    for meta in repo.fetch_series_catalog(conn):
        mode = "live" if meta["series_id"] in live_ids else "test"
        limit = max(2, int(math.ceil(float(s["window_days"]) * 86400 / int(meta["step_seconds"]))))
        rows = repo.fetch_monitor_window(conn, meta["series_id"], mode, limit)
        state = states.get(meta["name"], {})
        if mode == "live":
            rows = current_replay_loop(rows, meta.get("test_start"), state.get("shift_seconds"))
        metrics = window_metrics(
            rows,
            int(meta["step_seconds"]),
            refs.get(meta["name"], {}),
            now,
            mode,
            s,
            e2e_p95_ms=state.get("e2e_p95_ms") if mode == "live" else None,
            window_points=limit,
        )
        series_out.append({"series": meta["name"], "criticality": meta["criticality"], **metrics})

    # Live series are production; batch rows (stress set, series not in the
    # stream) stay visible in the table but do not drive the overall status.
    series_out.sort(key=lambda item: (item["mode"] != "live", item["series"]))
    live = [item for item in series_out if item["mode"] == "live"]
    scope = live or series_out
    monitors = {
        name: worst(item["statuses"][name] for item in scope) if scope else UNKNOWN
        for name in MONITORS
    }
    stream = stream_summary(states, now, repo.count_recent_live_decisions(conn, 60), s)
    return {
        "generated_at": now.isoformat() if now else None,
        "window_days": s["window_days"],
        "thresholds": s["thresholds"],
        "model": _model_view(active),
        "stream": stream,
        "series": series_out,
        "scope": "live" if live else "test",
        "monitors": monitors,
        "live_alerts": repo.fetch_live_alert_totals(conn),
        "status": worst(list(monitors.values()) + [stream["status"]] if states else monitors.values()),
    }


def _model_view(active: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not active:
        return None
    pilot = (active.get("metrics") or {}).get("pilot") or {}
    return {
        "model_version": active["model_version"],
        "data_version": active["data_version"],
        "code_version": active["code_version"],
        "nab_commit": active.get("nab_commit"),
        "trained_at": active["trained_at"].isoformat() if active.get("trained_at") else None,
        "activated_at": active["activated_at"].isoformat() if active.get("activated_at") else None,
        "f1": pilot.get("f1"),
        "recall": pilot.get("recall"),
        "precision": pilot.get("precision"),
    }


def transitions(
    previous: Dict[str, Dict[str, str]], series: Sequence[Dict[str, Any]]
) -> List[str]:
    """Human-readable status changes worth an operations log entry."""
    messages: List[str] = []
    for item in series:
        old_statuses = previous.get(item["series"], {})
        for monitor, new in item["statuses"].items():
            old = old_statuses.get(monitor, UNKNOWN)
            if new == old:
                continue
            if new in (WARN, ALERT) or (old in (WARN, ALERT) and new == OK):
                messages.append(
                    f"{item['series']}: {MONITORS[monitor]} {old} → {new} ({_value_text(monitor, item)})"
                )
    return messages


def _value_text(monitor: str, item: Dict[str, Any]) -> str:
    item = {k: ("—" if v is None else v) for k, v in item.items()}
    if monitor == "latency":
        return f"p95 {item.get('latency_p95_ms')} мс"
    if monitor == "e2e":
        return f"p95 {item.get('e2e_p95_ms')} мс"
    if monitor == "freshness":
        return f"{item.get('freshness_s')} с без новых точек"
    if monitor == "gaps":
        return f"{item.get('gaps')} из {item.get('expected_points')} точек"
    if monitor == "alerts":
        return f"W {item.get('warnings')} / I {item.get('incidents')} за окно"
    return f"PSI value {item.get('psi_value')}, evidence {item.get('psi_evidence')}"


def record_snapshot(conn, overview: Dict[str, Any], previous: Dict[str, Dict[str, str]]) -> Dict[str, Dict[str, str]]:
    repo.insert_snapshots(
        conn,
        [
            {
                "series_name": item["series"],
                "mode": item["mode"],
                "model_version": item.get("model_version"),
                "metrics": {k: v for k, v in item.items() if k not in ("series",)},
                "status": item["status"],
            }
            for item in overview["series"]
        ],
    )
    for message in transitions(previous, overview["series"]):
        repo.insert_log(conn, None, None, "MONITOR", message)
    # UNKNOWN means "no data yet" (e.g. drift window refilling after a replay
    # loop), not a state change: remember the last known status instead.
    memory: Dict[str, Dict[str, str]] = {}
    for item in overview["series"]:
        known = previous.get(item["series"], {})
        memory[item["series"]] = {
            name: (status if status != UNKNOWN else known.get(name, UNKNOWN))
            for name, status in item["statuses"].items()
        }
    return memory


_STATUS_VALUE = {UNKNOWN: -1, OK: 0, WARN: 1, ALERT: 2}


def _label(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(overview: Dict[str, Any]) -> str:
    lines: List[str] = []

    def metric(name: str, help_text: str, kind: str, samples: Iterable[tuple]) -> None:
        samples = [(labels, value) for labels, value in samples if value is not None]
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            label_text = ",".join(f'{k}="{_label(v)}"' for k, v in labels.items())
            lines.append(f"{name}{{{label_text}}} {float(value):g}" if label_text else f"{name} {float(value):g}")

    model = overview.get("model")
    metric(
        "nab_model_info", "Active model and data version", "gauge",
        [({k: model[k] for k in ("model_version", "data_version", "code_version")}, 1)] if model else [],
    )
    stream = overview["stream"]
    metric("nab_stream_running", "1 if the stream worker heartbeat is fresh", "gauge", [({}, int(stream["running"]))])
    metric("nab_stream_paused", "1 if every stream series is paused", "gauge", [({}, int(stream["paused"]))])
    metric("nab_stream_points_per_minute", "Live points decided in the last minute", "gauge",
           [({}, stream["points_per_minute"])])
    metric("nab_stream_emitted_total", "Points emitted by the stream worker", "counter", [({}, stream["emitted"])])
    metric("nab_stream_dropped_total", "Points dropped by fault injection", "counter", [({}, stream["dropped"])])

    series = overview["series"]

    def per_series(key: str) -> List[tuple]:
        return [({"series": s["series"], "mode": s["mode"]}, s.get(key)) for s in series]

    metric("nab_decision_latency_p95_ms", "p95 decision latency in the window", "gauge", per_series("latency_p95_ms"))
    metric("nab_e2e_latency_p95_ms", "p95 end-to-end point latency (stream)", "gauge", per_series("e2e_p95_ms"))
    metric("nab_freshness_seconds", "Seconds since the last live decision", "gauge", per_series("freshness_s"))
    metric("nab_gap_ratio", "Share of missing or imputed points in the window", "gauge", per_series("gap_ratio"))
    metric("nab_gap_max_steps", "Longest run of missing steps in the window", "gauge", per_series("max_gap_steps"))
    metric(
        "nab_alerts_window", "Alerts in the window by type", "gauge",
        [({"series": s["series"], "type": "WARNING"}, s.get("warnings")) for s in series]
        + [({"series": s["series"], "type": "INCIDENT"}, s.get("incidents")) for s in series],
    )
    metric(
        "nab_drift_psi", "Population stability index vs training reference", "gauge",
        [({"series": s["series"], "signal": sig}, s.get(f"psi_{sig}")) for s in series for sig in ("value", "evidence")],
    )
    metric(
        "nab_drift_ks_statistic", "Kolmogorov-Smirnov statistic vs training reference", "gauge",
        [({"series": s["series"], "signal": sig}, s.get(f"ks_{sig}")) for s in series for sig in ("value", "evidence")],
    )
    metric(
        "nab_monitor_status", "Monitor status: -1 unknown, 0 ok, 1 warn, 2 alert", "gauge",
        [({"series": s["series"], "monitor": m}, _STATUS_VALUE[st]) for s in series for m, st in s["statuses"].items()],
    )
    return "\n".join(lines) + "\n"
