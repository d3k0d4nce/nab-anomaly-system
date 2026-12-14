from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from .templates import render_template

STATUS_TEXT = {"ok": "OK", "warn": "WARN", "alert": "ALERT", "unknown": "—"}


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _num(value: Optional[float], digits: int = 0, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}{suffix}"


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{float(value) * 100:.0f}%"


def _fmt_ts(value: Any) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(str(value)).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return str(value)


def status_pill(level: str) -> str:
    level = level if level in STATUS_TEXT else "unknown"
    return f'<span class="pill st-{level}">{STATUS_TEXT[level]}</span>'


def _tile(label: str, value: str, level: str, hint: str) -> str:
    return (
        f'<div class="card kpi tile tile-{_esc(level)}">'
        f'<div class="label">{_esc(label)} {status_pill(level)}</div>'
        f'<div class="value">{value}</div><div class="hint">{hint}</div></div>'
    )


def _agg(report: Dict[str, Any]) -> Dict[str, Any]:
    agg = report.get("aggregate") or {}
    trials = int(agg.get("trials") or agg.get("scenarios") or 0)
    return {
        "scenarios": int(agg.get("scenarios") or 0),
        "trials": trials,
        "verified": int(agg.get("verified") or 0),
        "verified_ratio": float(agg.get("verified_ratio") or 0.0),
        "verified_scenarios": int(
            agg.get("verified_scenarios") or agg.get("verified") or 0
        ),
        "anomaly_scenarios": int(agg.get("anomaly_scenarios") or 0),
        "anomaly_trials": int(
            agg.get("anomaly_trials") or agg.get("anomaly_scenarios") or 0
        ),
        "anomaly_detected": int(agg.get("anomaly_detected") or 0),
        "mean_latency_points": agg.get("mean_latency_points"),
        "alerts": int(agg.get("alerts") or 0),
        "true_alerts": int(agg.get("true_alerts") or 0),
        "false_alerts": int(agg.get("false_alerts") or 0),
        "operator_minutes": float(agg.get("operator_minutes") or 0.0),
        "operator_minutes_mean": float(
            agg.get("operator_minutes_mean")
            or (
                float(agg.get("operator_minutes") or 0.0) / trials
                if trials
                else 0.0
            )
        ),
        "wasted_minutes": float(agg.get("wasted_minutes") or 0.0),
        "error_cost_units": float(agg.get("error_cost_units") or 0.0),
        "handling_cost_units": float(agg.get("handling_cost_units") or 0.0),
        "total_cost_units": float(agg.get("total_cost_units") or 0.0),
    }


def tiles_html(report: Dict[str, Any]) -> str:
    agg = _agg(report)
    detected = agg["anomaly_detected"]
    anomaly_trials = agg["anomaly_trials"]
    scenario_level = (
        "ok"
        if agg["scenarios"] and agg["verified_scenarios"] == agg["scenarios"]
        else "warn"
    )
    detection_level = (
        "ok" if anomaly_trials and detected == anomaly_trials else "warn"
    )
    if agg["false_alerts"] == 0:
        alert_level = "ok"
    elif agg["false_alerts"] <= 2:
        alert_level = "warn"
    else:
        alert_level = "alert"
    cost_level = "ok" if agg["error_cost_units"] == 0 else "warn"
    return "".join(
        [
            _tile(
                "Сценарии",
                f'{agg["verified_scenarios"]}/{agg["scenarios"]}',
                scenario_level,
                f'{agg["trials"]} прогонов',
            ),
            _tile(
                "Аномалии",
                f"{detected}/{anomaly_trials}",
                detection_level,
                f'задержка {_num(agg["mean_latency_points"], 1, " шага")}',
            ),
            _tile(
                "Тревоги",
                str(agg["alerts"]),
                alert_level,
                f'ложных {agg["false_alerts"]} · верных {agg["true_alerts"]}',
            ),
            _tile(
                "Труд и стоимость",
                _num(agg["operator_minutes"], 0, " мин"),
                cost_level,
                f'{_num(agg["operator_minutes_mean"], 1)} мин/прогон · '
                f'ошибки {_num(agg["error_cost_units"], 0)} у.е.',
            ),
        ]
    )


def _injection_text(row: Dict[str, Any]) -> str:
    injection = row.get("injection") or {}
    key = row.get("scenario")
    if key == "load_spike":
        return f"+{float(injection.get('sigma_factor', 0)):.1f}σ"
    if key == "series_gap":
        return f"{int(injection.get('length_steps', 0))} шагов"
    if key == "scale_shift":
        return f"×{float(injection.get('factor', 0)):.1f}"
    if key == "unknown_failure":
        return f"±{float(injection.get('amplitude', 0)):.1f}"
    return "—"


def _scenario_rows(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = report.get("scenarios")
    if rows:
        return list(rows)
    fallback = []
    for row in report.get("results", []):
        fallback.append(
            {
                **row,
                "trials": 1,
                "detected": 1 if row.get("detected") else 0,
                "verified": 1 if row.get("verified") else 0,
                "latency_points_mean": row.get("latency_points"),
                "alerts": row.get("alerts", 0),
                "operator_minutes_mean": row.get("operator_minutes", 0.0),
                "gap_ratio": row.get("gap_ratio", 0.0),
                "psi_value": row.get("psi_value"),
            }
        )
    return fallback


def scenario_rows_html(report: Dict[str, Any]) -> str:
    rows: List[str] = []
    for row in _scenario_rows(report):
        trials = int(row.get("trials") or 1)
        if row.get("kind") == "anomaly":
            detected = _esc(f'{int(row.get("detected") or 0)}/{trials}')
        else:
            detected = status_pill(row.get("gap_status", "unknown"))
        rows.append(
            "<tr>"
            f'<td>{_esc(row.get("title"))}</td>'
            f"<td>{_esc(_injection_text(row))}</td>"
            f"<td>{detected}</td>"
            f'<td>{int(row.get("verified") or 0)}/{trials}</td>'
            f'<td>{int(row.get("alerts") or 0)}</td>'
            f'<td>{_num(row.get("latency_points_mean"), 1) if row.get("kind") == "anomaly" else "—"}</td>'
            f'<td>{_num(row.get("operator_minutes_mean"), 1, " мин")}</td>'
            f'<td>{_num(row.get("error_cost_units"), 0, " у.е.")}</td>'
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr><td colspan="8" class="muted">Отчёта пока нет</td></tr>'
        )
    return "".join(rows)


def trial_rows_html(report: Dict[str, Any]) -> str:
    rows: List[str] = []
    for row in report.get("results", []):
        outcome = (
            ("обнаружено" if row.get("detected") else "пропущено")
            if row.get("kind") == "anomaly"
            else f'монитор {STATUS_TEXT.get(row.get("gap_status"), "—")}'
        )
        rows.append(
            "<tr>"
            f'<td>{_esc(row.get("title"))}</td>'
            f'<td>{int(row.get("trial") or 1)}</td>'
            f'<td>{_pct(row.get("fraction"))}</td>'
            f"<td>{_esc(outcome)}</td>"
            f'<td>{_esc(row.get("action") or "—")}</td>'
            f'<td>{_num(row.get("latency_points"), 0)}</td>'
            f'<td>{_num(row.get("peak_evidence"), 2)}</td>'
            f'<td>{int(row.get("alerts") or 0)}</td>'
            f'<td>{_num(row.get("operator_minutes"), 0, " мин")}</td>'
            f'<td>{_num(row.get("error_cost_units"), 0, " у.е.")}</td>'
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr><td colspan="10" class="muted">Детализация появится после запуска</td></tr>'
        )
    return "".join(rows)


def monitor_rows_html(report: Dict[str, Any]) -> str:
    rows: List[str] = []
    for row in _scenario_rows(report):
        rows.append(
            "<tr>"
            f'<td>{_esc(row.get("title"))}</td>'
            f'<td>{_pct(row.get("gap_ratio_max", row.get("gap_ratio")))}</td>'
            f'<td>{int(row.get("max_gap_steps") or 0)}</td>'
            f'<td>{status_pill(row.get("gap_status", "unknown"))}</td>'
            f'<td>{_num(row.get("psi_value_max", row.get("psi_value")), 3)}</td>'
            f'<td>{status_pill(row.get("psi_status", "unknown"))}</td>'
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr><td colspan="6" class="muted">Отчёта пока нет</td></tr>'
        )
    return "".join(rows)


def history_rows_html(history: Sequence[Dict[str, Any]]) -> str:
    rows: List[str] = []
    for item in reversed(list(history)):
        rows.append(
            "<tr>"
            f'<td>{_esc(_fmt_ts(item.get("generated_at")))}</td>'
            f'<td>{_esc(item.get("base") or "—")}</td>'
            f'<td>{int(item.get("trials") or 0)}</td>'
            f'<td>{int(item.get("anomaly_detected") or 0)}/'
            f'{int(item.get("anomaly_trials") or 0)}</td>'
            f'<td>{int(item.get("alerts") or 0)}</td>'
            f'<td>{_num(item.get("error_cost_units"), 0, " у.е.")}</td>'
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr><td colspan="6" class="muted">История появится после первого запуска</td></tr>'
        )
    return "".join(rows)


def run_panel_html(state: Optional[Dict[str, Any]]) -> str:
    state = state or {}
    status = str(state.get("status") or "idle")
    running = status == "running"
    done = int(state.get("progress_done") or 0)
    total = int(state.get("progress_total") or 0)
    percent = int(done * 100 / total) if total else (100 if status == "done" else 0)
    label = {
        "running": "Идёт тест…",
        "done": "Запустить ещё раз",
        "error": "Повторить тест",
    }.get(status, "Запустить тест")
    parts = [
        '<div class="sandbox-run">',
        f'<button id="run-sandbox"{" disabled" if running else ""}>{_esc(label)}</button>',
        f'<span id="sandbox-run-status" class="muted small">{_esc(state.get("message") or "Готов к запуску")}</span>',
    ]
    if running:
        parts.append(
            f'<progress id="sandbox-progress" max="100" value="{percent}"></progress>'
        )
    else:
        parts.append(
            '<progress id="sandbox-progress" max="100" value="0" hidden></progress>'
        )
    if state.get("error"):
        parts.append(
            f'<div class="error" id="sandbox-run-error">{_esc(state["error"])}</div>'
        )
    else:
        parts.append('<div class="error" id="sandbox-run-error" hidden></div>')
    parts.append("</div>")
    return "".join(parts)


def _labor_note(report: Dict[str, Any]) -> str:
    settings = report.get("settings") or {}
    warning = settings.get("response_warning_min")
    incident = settings.get("response_incident_min")
    check = settings.get("operator_check_minutes")
    gap = settings.get("gap_review_minutes")
    if None in (warning, incident, check, gap):
        return "Труд: время реакции + проверка; для разрыва добавляется осмотр."
    return (
        f"Труд: WARNING {float(warning):g} мин / INCIDENT {float(incident):g} мин "
        f"+ проверка {float(check):g} мин; разрыв +{float(gap):g} мин. "
        "Среднее — на один прогон."
    )


def _base_line(report: Dict[str, Any]) -> str:
    base = report.get("base") or {}
    parts: List[str] = []
    if base.get("name"):
        parts.append(str(base["name"]))
    if base.get("step_seconds"):
        parts.append(f'шаг {int(base["step_seconds"])} с')
    if base.get("rows"):
        parts.append(f'{int(base["rows"])} точек')
    if report.get("generated_at"):
        parts.append(f'отчёт от {_fmt_ts(report["generated_at"])}')
    return " · ".join(parts) or "—"


def sandbox_html(
    user: Dict[str, Any],
    report: Optional[Dict[str, Any]],
    state: Optional[Dict[str, Any]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    empty_note = ""
    if report is None:
        report = {
            "aggregate": {
                "scenarios": 0,
                "trials": 0,
                "verified": 0,
                "verified_ratio": 0.0,
                "verified_scenarios": 0,
                "anomaly_scenarios": 0,
                "anomaly_trials": 0,
                "anomaly_detected": 0,
                "mean_latency_points": None,
                "alerts": 0,
                "true_alerts": 0,
                "false_alerts": 0,
                "operator_minutes": 0.0,
                "operator_minutes_mean": 0.0,
                "wasted_minutes": 0.0,
                "error_cost_units": 0.0,
                "handling_cost_units": 0.0,
                "total_cost_units": 0.0,
            },
            "results": [],
            "scenarios": [],
        }
        empty_note = (
            '<div class="section card muted">Отчёта пока нет. '
            "Нажмите «Запустить тест».</div>"
        )
    history = history or report.get("history") or []
    scenarios = _scenario_rows(report)
    trials = report.get("results") or []
    return render_template(
        "sandbox.html",
        user_name=_esc(user.get("full_name") or user.get("login")),
        role=_esc(
            {"operator": "дежурный", "admin": "администратор"}.get(
                str(user.get("role")), user.get("role")
            )
        ),
        run_panel=run_panel_html(state),
        tiles=tiles_html(report),
        scenario_rows=scenario_rows_html(report),
        trial_rows=trial_rows_html(report),
        monitor_rows=monitor_rows_html(report),
        history_rows=history_rows_html(history),
        base_line=_esc(_base_line(report)),
        labor_note=_esc(_labor_note(report)),
        scenario_count=len(scenarios),
        trial_count=len(trials),
        empty_note=empty_note,
    )
