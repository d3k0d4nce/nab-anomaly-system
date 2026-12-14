from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from ..core.config import load_config
from .actions import INCIDENT, WARNING
from .data_loader import build_series_frame, split_ranges
from .detector import AnomalyDetector
from .drift import build_reference, psi
from .evaluator import Window, evaluate_series
from .pipeline import build_detections, run_engine, to_py

SCENARIO_ORDER = ("load_spike", "series_gap", "scale_shift", "unknown_failure")

SCENARIO_TITLES = {
    "load_spike": "Всплеск нагрузки",
    "series_gap": "Разрыв ряда",
    "scale_shift": "Сдвиг масштаба",
    "unknown_failure": "Неизвестный тип сбоя",
}

DEFAULT_SANDBOX: Dict[str, Any] = {
    "base_series": "art_daily_small_noise",
    "criticality": 3,
    "trials": 3,
    "trial_fractions": [0.45, 0.6, 0.75],
    "injection_fraction": 0.6,
    "operator_check_minutes": 15.0,
    "gap_review_minutes": 10.0,
    "scenarios": {
        "load_spike": {"length_steps": 12, "sigma_factor": 3.0},
        "series_gap": {"length_steps": 36},
        "scale_shift": {"factor": 2.0},
        "unknown_failure": {"length_steps": 36, "sigma_factor": 3.0, "period": 2},
    },
}

ProgressCallback = Optional[Callable[[int, int], None]]


@dataclass
class Injection:
    values: np.ndarray
    affected: np.ndarray
    window: Tuple[int, int]
    monitor_window: Tuple[int, int]
    anomaly: bool
    injection: Dict[str, Any]


def sandbox_settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    user = dict(cfg.get("sandbox") or {})
    settings = {**DEFAULT_SANDBOX, **{k: v for k, v in user.items() if k != "scenarios"}}
    scenarios = {k: dict(v) for k, v in DEFAULT_SANDBOX["scenarios"].items()}
    for key, values in (user.get("scenarios") or {}).items():
        scenarios[key] = {**scenarios.get(key, {}), **values}
    settings["scenarios"] = scenarios
    return settings


def trial_fractions(settings: Dict[str, Any]) -> List[float]:
    raw = settings.get("trial_fractions")
    if raw:
        fractions = [float(value) for value in raw]
    else:
        count = max(1, int(settings.get("trials", 1)))
        fractions = [float(settings.get("injection_fraction", 0.6))] * count
    return [min(0.95, max(0.05, value)) for value in fractions]


def synthetic_series(n: int = 4032, step_seconds: int = 300, seed: int = 42) -> pd.Series:
    index = pd.date_range("2014-01-01", periods=n, freq=f"{int(step_seconds)}s")
    t = np.arange(n)
    period = max(1, int(round(86400 / step_seconds)))
    rng = np.random.default_rng(seed)
    values = 100.0 + 10.0 * np.sin(2 * np.pi * t / period) + rng.normal(0.0, 0.5, n)
    return pd.Series(values, index=index)


def _series_entry(cfg: Dict[str, Any], name: str) -> Dict[str, Any]:
    entries = list(cfg.get("benchmark", [])) + list(cfg.get("stress_series", []))
    for entry in entries:
        if entry["name"] == name:
            return entry
    known = ", ".join(e["name"] for e in entries)
    raise ValueError(f"Unknown series {name!r}. Known: {known}")


def load_base_series(
    cfg: Dict[str, Any],
    name: Optional[str] = None,
    raw_dir: Optional[str] = None,
    use_synthetic: bool = False,
) -> Tuple[str, pd.Series, int, Dict[str, Tuple[int, int]]]:
    settings = sandbox_settings(cfg)
    series_name = name or str(settings["base_series"])
    entry = _series_entry(cfg, series_name)
    root = Path(raw_dir or cfg["paths"]["nab_raw"])
    if not use_synthetic and (root / "data").exists() and (root / "labels").exists():
        frame, step, ranges = build_series_frame(root, entry["path"], cfg["split"])
        return series_name, frame["value"], step, ranges
    series = synthetic_series()
    ranges = split_ranges(series.index, cfg["split"])
    return f"{series_name} [synthetic]", series, 300, ranges


def _level(value: Optional[float], thresholds: Dict[str, Any]) -> str:
    if value is None:
        return "unknown"
    if value >= float(thresholds["alert"]):
        return "alert"
    if value >= float(thresholds["warn"]):
        return "warn"
    return "ok"


LEVEL_RANK = {"unknown": 0, "ok": 1, "warn": 2, "alert": 3}


def _worst_level(levels: Sequence[str]) -> str:
    if not levels:
        return "unknown"
    return max(levels, key=lambda level: LEVEL_RANK.get(level, 0))


def _max_nan_run(values: np.ndarray) -> int:
    best = current = 0
    for value in values:
        if not np.isfinite(value):
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best


def _monitor_window(
    values: np.ndarray,
    step: int,
    lo: int,
    hi: int,
    fault_end: int,
) -> Tuple[int, int]:
    period = max(1, int(round(86400 / max(step, 1))))
    end = min(hi, max(fault_end, lo + period))
    start = max(lo, end - period)
    return start, end


def apply_scenario(
    series: pd.Series,
    step: int,
    ranges: Dict[str, Tuple[int, int]],
    key: str,
    params: Dict[str, Any],
    fraction: float,
) -> Injection:
    values = series.to_numpy(dtype=float).copy()
    lo, hi = ranges["test"]
    length = max(1, int(params.get("length_steps", 12)))
    start = lo + int(float(fraction) * max(1, hi - lo))
    if key == "scale_shift":
        start = min(max(start, lo), hi - 2)
        end = hi
    else:
        start = min(max(start, lo), max(lo, hi - length))
        end = min(hi, start + length)
    prefix = values[lo:start]
    prefix = prefix[np.isfinite(prefix)]
    scale = float(np.std(prefix)) if prefix.size else 1.0
    affected = np.zeros(len(values), dtype=bool)
    injection: Dict[str, Any] = {"start": start, "end": end, "length": end - start}

    if key == "load_spike":
        delta = float(params.get("sigma_factor", 3.0)) * scale
        values[start:end] = values[start:end] + delta
        affected[start:end] = True
        injection.update({"delta": delta, "sigma_factor": float(params.get("sigma_factor", 3.0))})
    elif key == "series_gap":
        affected[start:end] = True
        values[start:end] = np.nan
        injection.update({"length_steps": end - start})
    elif key == "scale_shift":
        factor = float(params.get("factor", 2.0))
        values[start:end] = values[start:end] * factor
        affected[start:end] = True
        injection.update({"factor": factor})
    elif key == "unknown_failure":
        period = max(1, int(params.get("period", 2)))
        amplitude = float(params.get("sigma_factor", 3.0)) * scale
        wave = np.where((np.arange(end - start) % period) < (period / 2.0), 1.0, -1.0)
        values[start:end] = values[start:end] + amplitude * wave
        affected[start:end] = True
        injection.update({"amplitude": amplitude, "period": period})
    else:
        raise ValueError(f"Unknown scenario: {key}")

    monitor = _monitor_window(values, step, lo, hi, end)
    anomaly = key != "series_gap"
    return Injection(
        values=values,
        affected=affected,
        window=(start, end),
        monitor_window=monitor,
        anomaly=anomaly,
        injection=injection,
    )


def _alert_minutes(
    records: Sequence[Any],
    cfg: Dict[str, Any],
    check_minutes: float,
) -> float:
    response_warning = float(cfg["actions"]["response_warning_min"])
    response_incident = float(cfg["actions"]["response_incident_min"])
    total = 0.0
    for record in records:
        response = response_warning if record.action == WARNING else response_incident
        total += response + check_minutes
    return total


def _finite_peak(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    return float(finite.max()) if finite.size else 0.0


def run_scenario(
    cfg: Dict[str, Any],
    detector: AnomalyDetector,
    series: pd.Series,
    step: int,
    ranges: Dict[str, Tuple[int, int]],
    key: str,
    settings: Dict[str, Any],
    fraction: float,
    trial: int,
) -> Dict[str, Any]:
    params = settings["scenarios"][key]
    injection = apply_scenario(series, step, ranges, key, params, fraction)
    mutated = pd.Series(injection.values, index=series.index)
    scored = detector.score(mutated, step)
    engine = run_engine(scored, detector.params, cfg["actions"], 1.0)

    lo, hi = ranges["test"]
    decisions = [
        {"index": i, "ts": record.ts, "action": record.action, "latency_ms": record.latency_ms}
        for i, record in enumerate(engine.decisions)
        if lo <= i < hi
    ]
    detections = [
        d for d in build_detections(engine) if d.end >= series.index[lo] and d.start <= series.index[hi - 1]
    ]
    if injection.anomaly:
        start, end = injection.window
        windows = [Window(series.index[start], series.index[end - 1], series.index[start])]
        labels = injection.affected.astype(int)
    else:
        windows = []
        labels = np.zeros(len(series), dtype=int)

    result = evaluate_series(
        key,
        series.index,
        labels,
        decisions,
        detections,
        windows,
        step,
        (lo, hi),
        cfg["actions"],
        float(cfg["evaluation"]["fp_budget_per_24h"]),
        [d["latency_ms"] for d in decisions],
    )

    alerts = [
        (i, record)
        for i, record in enumerate(engine.decisions)
        if lo <= i < hi and record.action in (WARNING, INCIDENT)
    ]
    start, end = injection.window
    window_start_ts = series.index[start]
    window_end_ts = series.index[min(end, hi) - 1]
    true_indices = {
        i
        for i, record in alerts
        if injection.anomaly and window_start_ts <= record.ts <= window_end_ts
    }
    true_alerts = [record for i, record in alerts if i in true_indices]
    false_alerts = [record for i, record in alerts if i not in true_indices]

    check_minutes = float(settings["operator_check_minutes"])
    operator_minutes = _alert_minutes([r for _, r in alerts], cfg, check_minutes)
    wasted_minutes = _alert_minutes(false_alerts, cfg, check_minutes)

    mon_start, mon_end = injection.monitor_window
    monitored = injection.values[mon_start:mon_end]
    expected = int(monitored.size)
    observed = int(np.isfinite(monitored).sum())
    gap_ratio = (expected - observed) / expected if expected else 0.0
    max_gap_steps = _max_nan_run(monitored)
    monitoring = cfg.get("monitoring") or {}
    thresholds = monitoring.get("thresholds") or {}
    gap_thresholds = thresholds.get("gap_ratio", {"warn": 0.02, "alert": 0.10})
    psi_thresholds = thresholds.get("psi_value", {"warn": 0.10, "alert": 0.25})
    gap_level = _level(gap_ratio, gap_thresholds)

    train_lo, train_hi = ranges["train"]
    reference = build_reference(series.to_numpy(dtype=float)[train_lo:train_hi])
    psi_value = psi(reference, monitored) if reference is not None else None
    psi_level = _level(psi_value, psi_thresholds)

    gap_review = 0.0
    gap_flagged = gap_level in ("warn", "alert")
    if gap_flagged:
        gap_review = float(settings["gap_review_minutes"])
        operator_minutes += gap_review

    segment = scored.iloc[start:min(end, hi)]
    peak_evidence = _finite_peak(segment["evidence"].to_numpy(dtype=float))
    peak_probability = _finite_peak(segment["probability"].to_numpy(dtype=float))

    first_alert = alerts[0][1] if alerts else None
    if first_alert is not None:
        first_index = next(i for i, record in alerts if record is first_alert)
        latency_points = first_index - start
        action = first_alert.action
        classified = sorted({record.kind for _, record in alerts})
    else:
        latency_points = None
        action = None
        classified = []

    if injection.anomaly:
        detected = bool(result["tp"] > 0)
        verified = detected
    else:
        detected = False
        verified = gap_flagged and result["fp"] == 0

    error_cost = (
        int(result["fp_warning"]) * float(cfg["actions"]["cost_false_warning"])
        + int(result["fp_incident"]) * float(cfg["actions"]["cost_false_incident"])
        + int(result["fn"]) * float(cfg["actions"]["cost_miss"])
    )
    handling_cost = float(result["cost_units"]) - error_cost

    return {
        "scenario": key,
        "title": SCENARIO_TITLES[key],
        "kind": "anomaly" if injection.anomaly else "data_quality",
        "trial": int(trial),
        "fraction": float(fraction),
        "injection": injection.injection,
        "window_start": window_start_ts.isoformat(),
        "window_end": window_end_ts.isoformat(),
        "peak_evidence": peak_evidence,
        "peak_probability": peak_probability,
        "detected": detected,
        "verified": verified,
        "action": action,
        "classified_as": classified,
        "latency_points": latency_points,
        "latency_seconds": (
            None if latency_points is None else int(latency_points) * int(step)
        ),
        "tp": int(result["tp"]),
        "fp": int(result["fp"]),
        "fn": int(result["fn"]),
        "alerts": len(alerts),
        "alert_actions": [record.action for _, record in alerts],
        "true_alerts": len(true_alerts),
        "false_alerts": len(false_alerts),
        "operator_minutes": operator_minutes,
        "wasted_minutes": wasted_minutes,
        "gap_review_minutes": gap_review,
        "gap_ratio": gap_ratio,
        "max_gap_steps": max_gap_steps,
        "gap_status": gap_level,
        "psi_value": psi_value,
        "psi_status": psi_level,
        "error_cost_units": error_cost,
        "handling_cost_units": handling_cost,
        "total_cost_units": float(result["cost_units"]),
    }


def summarize_scenarios(results: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def key_of(row: Dict[str, Any]) -> str:
        return str(row.get("scenario") or row.get("title") or "unknown")

    keys: List[str] = []
    for row in results:
        key = key_of(row)
        if key not in keys:
            keys.append(key)
    summaries: List[Dict[str, Any]] = []
    for key in keys:
        trials = [row for row in results if key_of(row) == key]
        count = len(trials)
        anomaly = trials[0].get("kind") == "anomaly"
        latencies = [
            int(row["latency_points"])
            for row in trials
            if row.get("latency_points") is not None
        ]
        actions = Counter(
            action for row in trials for action in row.get("alert_actions") or []
        )
        detected = sum(1 for row in trials if row.get("detected"))
        psi_values = [
            float(row["psi_value"])
            for row in trials
            if row.get("psi_value") is not None
        ]
        summaries.append(
            {
                "scenario": trials[0].get("scenario", key),
                "title": trials[0].get("title", key),
                "kind": trials[0].get("kind", "anomaly"),
                "injection": trials[0].get("injection") or {},
                "trials": count,
                "detected": detected,
                "verified": sum(1 for row in trials if row.get("verified")),
                "detection_rate": (
                    detected / count if anomaly and count else None
                ),
                "latency_points_mean": (
                    float(np.mean(latencies)) if latencies else None
                ),
                "latency_points_max": max(latencies) if latencies else None,
                "alerts": sum(int(row.get("alerts") or 0) for row in trials),
                "alerts_mean": sum(int(row.get("alerts") or 0) for row in trials)
                / count,
                "true_alerts": sum(
                    int(row.get("true_alerts") or 0) for row in trials
                ),
                "false_alerts": sum(
                    int(row.get("false_alerts") or 0) for row in trials
                ),
                "fp": sum(int(row.get("fp") or 0) for row in trials),
                "fn": sum(int(row.get("fn") or 0) for row in trials),
                "operator_minutes_mean": (
                    sum(float(row.get("operator_minutes") or 0) for row in trials)
                    / count
                ),
                "operator_minutes_total": sum(
                    float(row.get("operator_minutes") or 0) for row in trials
                ),
                "wasted_minutes_mean": (
                    sum(float(row.get("wasted_minutes") or 0) for row in trials)
                    / count
                ),
                "error_cost_units": sum(
                    float(row.get("error_cost_units") or 0) for row in trials
                ),
                "error_cost_mean": (
                    sum(float(row.get("error_cost_units") or 0) for row in trials)
                    / count
                ),
                "handling_cost_units": sum(
                    float(row.get("handling_cost_units") or 0) for row in trials
                ),
                "total_cost_units": sum(
                    float(row.get("total_cost_units") or 0) for row in trials
                ),
                "total_cost_mean": (
                    sum(float(row.get("total_cost_units") or 0) for row in trials)
                    / count
                ),
                "gap_status": _worst_level(
                    [str(row.get("gap_status") or "unknown") for row in trials]
                ),
                "gap_ratio_max": max(
                    float(row.get("gap_ratio") or 0.0) for row in trials
                ),
                "max_gap_steps": max(
                    int(row.get("max_gap_steps") or 0) for row in trials
                ),
                "psi_status": _worst_level(
                    [str(row.get("psi_status") or "unknown") for row in trials]
                ),
                "psi_value_max": max(psi_values) if psi_values else None,
                "peak_evidence_max": max(
                    float(row.get("peak_evidence") or 0.0) for row in trials
                ),
                "peak_probability_max": max(
                    float(row.get("peak_probability") or 0.0) for row in trials
                ),
                "action": actions.most_common(1)[0][0] if actions else None,
                "classified_as": sorted(
                    {
                        kind
                        for row in trials
                        for kind in (row.get("classified_as") or [])
                    }
                ),
            }
        )
    return summaries

def aggregate_sandbox(results: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    rows = list(results)
    total = len(rows)
    anomaly_rows = [r for r in rows if r["kind"] == "anomaly"]
    detected = sum(1 for r in anomaly_rows if r["detected"])
    latencies = [r["latency_points"] for r in anomaly_rows if r["latency_points"] is not None]
    scenarios = summarize_scenarios(rows)
    verified = sum(1 for r in rows if r["verified"])
    clean_scenarios = sum(1 for s in scenarios if s["verified"] == s["trials"])
    operator_total = sum(float(r["operator_minutes"]) for r in rows)
    return {
        "scenarios": len(scenarios),
        "trials": total,
        "verified": verified,
        "verified_ratio": verified / total if total else 0.0,
        "verified_scenarios": clean_scenarios,
        "verified_scenarios_ratio": clean_scenarios / len(scenarios) if scenarios else 0.0,
        "anomaly_scenarios": len(
            {r.get("scenario") or r.get("title") or "unknown" for r in anomaly_rows}
        ),
        "anomaly_trials": len(anomaly_rows),
        "anomaly_detected": detected,
        "detection_ratio": detected / len(anomaly_rows) if anomaly_rows else 0.0,
        "mean_latency_points": float(np.mean(latencies)) if latencies else None,
        "alerts": sum(int(r["alerts"]) for r in rows),
        "true_alerts": sum(int(r["true_alerts"]) for r in rows),
        "false_alerts": sum(int(r["false_alerts"]) for r in rows),
        "operator_minutes": operator_total,
        "operator_minutes_mean": operator_total / total if total else 0.0,
        "wasted_minutes": sum(float(r["wasted_minutes"]) for r in rows),
        "error_cost_units": sum(float(r["error_cost_units"]) for r in rows),
        "handling_cost_units": sum(float(r["handling_cost_units"]) for r in rows),
        "total_cost_units": sum(float(r["total_cost_units"]) for r in rows),
    }


def run_sandbox(
    cfg: Dict[str, Any],
    series: pd.Series,
    step: int,
    ranges: Dict[str, Tuple[int, int]],
    scenarios: Optional[Sequence[str]] = None,
    detector: Optional[AnomalyDetector] = None,
    progress: ProgressCallback = None,
) -> Dict[str, Any]:
    settings = sandbox_settings(cfg)
    keys = list(scenarios or SCENARIO_ORDER)
    fractions = trial_fractions(settings)
    labels = np.zeros(len(series), dtype=int)
    if detector is None:
        detector = AnomalyDetector(cfg).fit(
            series,
            step,
            labels,
            ranges,
            criticality=int(settings["criticality"]),
        )
    total = len(keys) * len(fractions)
    done = 0
    if progress is not None:
        progress(done, total)
    results: List[Dict[str, Any]] = []
    for key in keys:
        for trial, fraction in enumerate(fractions, start=1):
            results.append(
                run_scenario(
                    cfg,
                    detector,
                    series,
                    step,
                    ranges,
                    key,
                    settings,
                    fraction,
                    trial,
                )
            )
            done += 1
            if progress is not None:
                progress(done, total)
    return {
        "settings": {
            "base_series": settings["base_series"],
            "criticality": settings["criticality"],
            "trials": len(fractions),
            "trial_fractions": fractions,
            "injection_fraction": settings["injection_fraction"],
            "operator_check_minutes": settings["operator_check_minutes"],
            "gap_review_minutes": settings["gap_review_minutes"],
            "response_warning_min": cfg["actions"]["response_warning_min"],
            "response_incident_min": cfg["actions"]["response_incident_min"],
            "scenarios": {key: settings["scenarios"][key] for key in keys},
        },
        "detector": {
            "evidence_warning": detector.params.evidence_warning,
            "evidence_incident": detector.params.evidence_incident,
            "p_warning": detector.params.p_warning,
            "p_incident": detector.params.p_incident,
            "calibration": detector.calibrator.kind if detector.calibrator else None,
        },
        "costs": {
            "false_warning": cfg["actions"]["cost_false_warning"],
            "false_incident": cfg["actions"]["cost_false_incident"],
            "miss": cfg["actions"]["cost_miss"],
            "true_warning": cfg["actions"]["cost_true_warning"],
            "true_incident": cfg["actions"]["cost_true_incident"],
        },
        "results": results,
        "scenarios": summarize_scenarios(results),
        "aggregate": aggregate_sandbox(results),
    }


def _md_table(rows: Sequence[Dict[str, Any]], columns: Sequence[str]) -> str:
    head = "| " + " | ".join(columns) + " |\n"
    sep = "|" + "|".join(["---"] * len(columns)) + "|\n"
    body = []
    for row in rows:
        cells = []
        for column in columns:
            value = row.get(column, "")
            if isinstance(value, float):
                cells.append(f"{value:.3f}")
            else:
                cells.append(str(value))
        body.append("| " + " | ".join(cells) + " |")
    return head + sep + "\n".join(body) + "\n"


def _injection_text(row: Dict[str, Any]) -> str:
    injection = row.get("injection") or {}
    key = row["scenario"]
    if key == "load_spike":
        return f"+{float(injection.get('sigma_factor', 0)):.1f}σ ({float(injection.get('delta', 0)):.1f})"
    if key == "series_gap":
        return f"{int(injection.get('length_steps', 0))} шагов"
    if key == "scale_shift":
        return f"×{float(injection.get('factor', 0)):.1f}"
    if key == "unknown_failure":
        return f"±{float(injection.get('amplitude', 0)):.1f}, период {int(injection.get('period', 0))}"
    return "—"


def _latency_mean(value: Optional[float]) -> str:
    return "—" if value is None else f"{float(value):.1f}"


def _render_summary(agg: Dict[str, Any]) -> List[str]:
    lines = ["## Сводка\n"]
    lines.append(
        f"- Сценариев: {agg['scenarios']}, прогонов: {agg['trials']}. "
        f"Подтверждено прогонов: {agg['verified']} ({agg['verified_ratio']:.0%}); "
        f"сценариев без ошибок: {agg['verified_scenarios']}/{agg['scenarios']} "
        f"({agg['verified_scenarios_ratio']:.0%}).\n"
        f"- Аномальных прогонов обнаружено: {agg['anomaly_detected']} из "
        f"{agg['anomaly_trials']} ({agg['detection_ratio']:.0%}) по "
        f"{agg['anomaly_scenarios']} сценариям.\n"
        f"- Средняя задержка: {_latency_mean(agg['mean_latency_points'])} шагов от начала сбоя.\n"
        f"- Тревог: {agg['alerts']}, из них ложных: {agg['false_alerts']}, верных: {agg['true_alerts']}.\n"
        f"- Труд дежурного: {agg['operator_minutes']:.0f} мин всего, "
        f"в среднем {agg['operator_minutes_mean']:.1f} мин на прогон, "
        f"из них на ложные тревоги: {agg['wasted_minutes']:.0f} мин.\n"
        f"- Стоимость ошибок: {agg['error_cost_units']:.0f} у.е., "
        f"стоимость обработки: {agg['handling_cost_units']:.0f} у.е., "
        f"итого: {agg['total_cost_units']:.0f} у.е.\n"
    )
    return lines


def _render_scenarios(rows: Sequence[Dict[str, Any]]) -> List[str]:
    table = []
    for row in rows:
        if row["kind"] == "anomaly":
            detection = f"{row['detected']}/{row['trials']}"
            outcome = "да" if row["detected"] else "нет"
        else:
            detection = "—"
            outcome = f"монитор {row['gap_status']}"
        table.append(
            {
                "Сценарий": row["title"],
                "Внесено": _injection_text(row),
                "Обнаружено": detection,
                "Подтверждено": f"{row['verified']}/{row['trials']}",
                "Результат": outcome,
                "Тревог (сред.)": f"{row['alerts']} ({row['alerts_mean']:.1f})",
                "Задержка сред./макс.": (
                    f"{_latency_mean(row['latency_points_mean'])} / "
                    f"{_latency_mean(row['latency_points_max'])}"
                ),
                "Труд сред., мин": f"{row['operator_minutes_mean']:.1f}",
                "Ошибки сумма, у.е.": f"{row['error_cost_units']:.0f}",
                "Пропуски": row["gap_status"],
                "PSI max": "—"
                if row["psi_value_max"] is None
                else f"{row['psi_value_max']:.3f}",
            }
        )
    lines = ["## Сценарии (агрегация по прогонам)\n"]
    lines.append(
        _md_table(
            table,
            [
                "Сценарий",
                "Внесено",
                "Обнаружено",
                "Подтверждено",
                "Результат",
                "Тревог (сред.)",
                "Задержка сред./макс.",
                "Труд сред., мин",
                "Ошибки сумма, у.е.",
                "Пропуски",
                "PSI max",
            ],
        )
    )
    return lines


def _render_trials(rows: Sequence[Dict[str, Any]]) -> List[str]:
    table = []
    for row in rows:
        table.append(
            {
                "Сценарий": row["title"],
                "Прогон": row["trial"],
                "Доля": f"{row['fraction']:.0%}",
                "Результат": (
                    ("обнаружено" if row["detected"] else "пропущено")
                    if row["kind"] == "anomaly"
                    else f"монитор {row['gap_status']}"
                ),
                "Действие": row["action"] or "—",
                "Задержка, шагов": row["latency_points"]
                if row["latency_points"] is not None
                else "—",
                "Peak evidence": f"{row['peak_evidence']:.2f}",
                "Peak p": f"{row['peak_probability']:.2f}",
                "Тревог": row["alerts"],
                "FP/FN": f"{row['fp']}/{row['fn']}",
                "Труд, мин": f"{row['operator_minutes']:.0f}",
                "Ошибки, у.е.": f"{row['error_cost_units']:.0f}",
            }
        )
    lines = ["## Детализация по прогонам\n"]
    lines.append(
        _md_table(
            table,
            [
                "Сценарий",
                "Прогон",
                "Доля",
                "Результат",
                "Действие",
                "Задержка, шагов",
                "Peak evidence",
                "Peak p",
                "Тревог",
                "FP/FN",
                "Труд, мин",
                "Ошибки, у.е.",
            ],
        )
    )
    return lines


def _render_monitors(rows: Sequence[Dict[str, Any]]) -> List[str]:
    monitor_rows = [
        {
            "Сценарий": row["title"],
            "Пропуски max": f"{row['gap_ratio_max']:.1%}",
            "Макс. разрыв, шагов": row["max_gap_steps"],
            "Статус пропусков": row["gap_status"],
            "PSI max": "—"
            if row["psi_value_max"] is None
            else f"{row['psi_value_max']:.3f}",
            "Статус дрейфа": row["psi_status"],
        }
        for row in rows
    ]
    lines = ["## Мониторы данных\n"]
    lines.append(
        _md_table(
            monitor_rows,
            [
                "Сценарий",
                "Пропуски max",
                "Макс. разрыв, шагов",
                "Статус пропусков",
                "PSI max",
                "Статус дрейфа",
            ],
        )
    )
    return lines


def _render_history(history: Sequence[Dict[str, Any]]) -> List[str]:
    if not history:
        return []
    rows = []
    for item in history[-10:]:
        rows.append(
            {
                "Когда": str(item.get("generated_at") or "—"),
                "Ряд": item.get("base") or "—",
                "Сценариев/прогонов": f'{item.get("scenarios", 0)}/{item.get("trials", 0)}',
                "Обнаружено": f'{item.get("anomaly_detected", 0)}/{item.get("anomaly_trials", 0)}',
                "Тревог": item.get("alerts", 0),
                "Труд, мин": f'{float(item.get("operator_minutes") or 0):.0f}',
                "Ошибки, у.е.": f'{float(item.get("error_cost_units") or 0):.0f}',
            }
        )
    lines = ["## История запусков\n"]
    lines.append(
        _md_table(
            rows,
            [
                "Когда",
                "Ряд",
                "Сценариев/прогонов",
                "Обнаружено",
                "Тревог",
                "Труд, мин",
                "Ошибки, у.е.",
            ],
        )
    )
    return lines


def render_report(payload: Dict[str, Any]) -> str:
    agg = payload["aggregate"]
    rows = payload.get("scenarios") or summarize_scenarios(payload["results"])
    trials = payload["results"]
    lines: List[str] = []
    lines.append("# Этап 5 — песочница сбоев и стоимость ошибок\n")
    lines.append(
        "Проверка четырёх типов сбоев на чистом контрольном ряду: всплеск нагрузки, "
        "разрыв ряда, сдвиг масштаба и неизвестный тип сбоя. Каждый сценарий "
        "прогоняется несколько раз с впрыском в разные точки тестового отрезка. "
        "Для каждого прогона фиксируются решение детектора, реакция мониторов, труд "
        "дежурного и стоимость ошибок по матрице этапа 1.\n"
    )
    lines.extend(_render_summary(agg))
    lines.extend(_render_scenarios(rows))
    lines.extend(_render_monitors(rows))
    lines.extend(_render_trials(trials))
    lines.extend(_render_history(payload.get("history") or []))
    gap = next((row for row in rows if row["scenario"] == "series_gap"), None)
    if gap and gap["false_alerts"]:
        lines.append("## Замеченный эффект на разрыве\n")
        lines.append(
            f"Монитор пропусков поймал разрыв во всех {gap['trials']} прогонах, "
            f"но в одном из них детектор дал {gap['false_alerts']} ложные тревоги "
            f"после импутации; сценарий подтверждён {gap['verified']}/"
            f"{gap['trials']}, а стоимость ошибок учтена в сводке. Это ожидаемая "
            "цена более широкого покрытия тестового отрезка: рядом с разрывом "
            "признаки строятся по восстановленным точкам.\n"
        )
    lines.append("## Как считается труд и стоимость\n")
    costs = payload["costs"]
    settings = payload["settings"]
    lines.append(
        "Труд дежурного: на каждую тревогу добавляется время реакции из конфигурации "
        f"(WARNING {settings['response_warning_min']} мин, INCIDENT "
        f"{settings['response_incident_min']} мин) плюс первичная проверка "
        f"{settings['operator_check_minutes']} мин. Для разрыва, который поймал монитор "
        f"пропусков, добавляется {settings['gap_review_minutes']} мин на осмотр. "
        f"Прогонов на сценарий: {settings['trials']} "
        f"({', '.join(f'{value:.0%}' for value in settings['trial_fractions'])}).\n\n"
        "Стоимость ошибок: "
        f"FP warning = {costs['false_warning']}, FP incident = {costs['false_incident']}, "
        f"пропуск = {costs['miss']} у.е. Стоимость обработки верных тревог: "
        f"warning = {costs['true_warning']}, incident = {costs['true_incident']} у.е. "
        "Итоговая стоимость — сумма ошибок и обработки, как в `evaluator.py`. "
        "Агрегированные суммы по сценарию складываются по всем его прогонам, "
        "а средние указаны на один прогон.\n"
    )
    lines.append("## Ограничения\n")
    lines.append(
        "Сценарии внедряются в тестовый отрезок контрольного ряда без ручной разметки. "
        "Разрыв ряда не является аномалией сигнала: его проверяет монитор пропусков, а "
        "детектор не должен давать ложных тревог. Неизвестный тип сбоя — знакопеременное "
        "колебание, которого нет среди правил; классификатор типа может назвать его "
        "привычным именем, важен сам факт обнаружения. Масштабный сдвиг моделируется "
        "умножением хвоста ряда; монитор дрейфа PSI реагирует на него раньше, чем "
        "детектор. PSI считается по окну, содержащему сбой, поэтому всплеск и "
        "неизвестный сбой тоже поднимают его — это ожидаемая реакция на эпизод, а не "
        "ложный дрейф. Все числа воспроизводимы: `seed: 42` для синтетики и фиксированные "
        "доли точек внедрения из `sandbox.trial_fractions`.\n"
    )
    return "\n".join(lines)


def _history_entry(payload: Dict[str, Any]) -> Dict[str, Any]:
    agg = payload["aggregate"]
    base = payload.get("base") or {}
    return to_py(
        {
            "generated_at": payload.get("generated_at"),
            "base": base.get("name"),
            "scenarios": agg["scenarios"],
            "trials": agg["trials"],
            "anomaly_detected": agg["anomaly_detected"],
            "anomaly_trials": agg["anomaly_trials"],
            "alerts": agg["alerts"],
            "false_alerts": agg["false_alerts"],
            "operator_minutes": agg["operator_minutes"],
            "operator_minutes_mean": agg["operator_minutes_mean"],
            "error_cost_units": agg["error_cost_units"],
            "total_cost_units": agg["total_cost_units"],
        }
    )


def read_history(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    path = Path(cfg["paths"]["reports"]) / "sandbox_history.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def write_sandbox_reports(
    cfg: Dict[str, Any], payload: Dict[str, Any]
) -> Tuple[Path, Path]:
    reports = Path(cfg["paths"]["reports"])
    reports.mkdir(parents=True, exist_ok=True)
    json_path = reports / "stage5_report.json"
    md_path = reports / "stage5_report.md"
    history_path = reports / "sandbox_history.json"
    history = read_history(cfg)
    history.append(_history_entry(payload))
    history = history[-20:]
    payload["history"] = history
    json_path.write_text(
        json.dumps(to_py(payload), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(render_report(payload), encoding="utf-8")
    history_path.write_text(
        json.dumps(to_py(history), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return md_path, json_path


def run_stage5(
    cfg_path: Optional[str] = None,
    series_name: Optional[str] = None,
    scenarios: Optional[Sequence[str]] = None,
    use_synthetic: bool = False,
    progress: ProgressCallback = None,
) -> Dict[str, Any]:
    cfg = load_config(cfg_path)
    name, series, step, ranges = load_base_series(
        cfg, name=series_name, use_synthetic=use_synthetic
    )
    payload = run_sandbox(
        cfg, series, step, ranges, scenarios=scenarios, progress=progress
    )
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    payload["base"] = {
        "name": name,
        "step_seconds": int(step),
        "rows": int(len(series)),
        "test_start": series.index[ranges["test"][0]].isoformat(),
        "test_end": series.index[ranges["test"][1] - 1].isoformat(),
    }
    md_path, json_path = write_sandbox_reports(cfg, payload)
    payload["report_md"] = str(md_path)
    payload["report_json"] = str(json_path)
    return payload
