"""HTML fragments of the monitoring page (server-rendered, refreshed by JS)."""
from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Sequence

from ..infrastructure.repository import normalize_ts
from .templates import render_template

STATUS_TEXT = {"ok": "OK", "warn": "WARN", "alert": "ALERT", "unknown": "—"}
MODE_TEXT = {"live": "поток", "test": "пакет (test)"}
SCOPE_TEXT = {
    "live": "Плитки и общий статус — по рядам потока; пакетные ряды в таблице — справочно.",
    "test": "Поток не запущен: плитки посчитаны по пакетным данным (test).",
}


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _num(value: Optional[float], digits: int = 2, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}{suffix}"


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{float(value) * 100:.1f}%"


def _ts(value: Any) -> str:
    if not value:
        return "—"
    return normalize_ts(value).strftime("%Y-%m-%d %H:%M:%S")


def status_pill(level: str) -> str:
    level = level if level in STATUS_TEXT else "unknown"
    return f'<span class="pill st-{level}">{STATUS_TEXT[level]}</span>'


def _cell(text: str, level: str) -> str:
    return f'<td class="cell-{_esc(level)}">{text}</td>'


def _tile(label: str, value: str, level: str, hint: str) -> str:
    return (
        f'<div class="card kpi tile tile-{_esc(level)}">'
        f'<div class="label">{_esc(label)} {status_pill(level)}</div>'
        f'<div class="value">{value}</div><div class="hint">{hint}</div></div>'
    )


def _max(series: Sequence[Dict[str, Any]], key: str) -> Optional[Dict[str, Any]]:
    present = [s for s in series if s.get(key) is not None]
    return max(present, key=lambda s: s[key]) if present else None


def tiles_html(overview: Dict[str, Any]) -> str:
    scope = overview.get("scope", "test")
    series = [s for s in overview["series"] if s["mode"] == scope] or overview["series"]
    monitors = overview["monitors"]
    stream = overview["stream"]
    model = overview.get("model")

    age = stream.get("heartbeat_age_s")
    stream_hint = (
        f"{stream['points_per_minute']} точек/мин · пульс {_num(age, 0)} с назад · "
        f"потеряно {stream['dropped']}"
        if stream["series"]
        else "запустите сервис stream"
    )
    if model:
        model_tile = _tile(
            "Модель",
            f'<span class="mono">{_esc(model["model_version"])}</span>',
            "ok",
            f'данные <span class="mono">{_esc(model["data_version"])}</span> · F1 {_num(model.get("f1"), 3)}',
        )
    else:
        model_tile = _tile("Модель", "нет реестра", "warn", "запустите pipeline, чтобы зарегистрировать версию")

    lat = _max(series, "latency_p95_ms")
    e2e = _max(series, "e2e_p95_ms")
    gaps = _max(series, "gap_ratio")
    drift = _max(series, "drift_score")
    alerts_total = sum(int(s.get("alerts_window") or 0) for s in series)
    live = overview.get("live_alerts", {})
    return "".join(
        [
            _tile("Поток", _esc(stream["state"]), stream["status"], stream_hint),
            model_tile,
            _tile(
                "Задержка p95",
                _num(lat["latency_p95_ms"] if lat else None, 1, " мс"),
                worst_of(monitors, "latency", "e2e"),
                f"сквозная p95 {_num(e2e['e2e_p95_ms'] if e2e else None, 1, ' мс')}",
            ),
            _tile(
                "Пропуски",
                _pct(gaps["gap_ratio"] if gaps else None),
                monitors["gaps"],
                f"худший ряд: {_esc(gaps['series']) if gaps else '—'} · "
                f"макс. разрыв {max((s.get('max_gap_steps') or 0) for s in series) if series else 0} шагов",
            ),
            _tile(
                "Тревоги за окно",
                str(alerts_total),
                monitors["alerts"],
                f"за {_num(overview['window_days'], 0)} сут. данных · всего в потоке "
                f"W {live.get('WARNING', 0)} / I {live.get('INCIDENT', 0)}",
            ),
            _tile(
                "Дрейф PSI",
                (
                    f"{_num(drift['psi_value'], 2)} / {_num(drift['psi_evidence'], 2)}"
                    if drift
                    else "—"
                ),
                monitors["drift"],
                f"value / evidence · худший ряд: {_esc(drift['series']) if drift else '—'}",
            ),
        ]
    )


def worst_of(monitors: Dict[str, str], *names: str) -> str:
    order = {"unknown": 0, "ok": 1, "warn": 2, "alert": 3}
    return max((monitors.get(n, "unknown") for n in names), key=lambda lv: order.get(lv, 0))


def series_rows_html(overview: Dict[str, Any]) -> str:
    rows: List[str] = []
    for s in overview["series"]:
        st = s["statuses"]
        drift_text = f"{_num(s.get('psi_value'), 3)} / {_num(s.get('psi_evidence'), 3)}"
        if s.get("ks_value") is not None:
            drift_text += (
                f'<div class="muted">KS {_num(s.get("ks_value"), 2)} (p={_esc(s.get("ks_value_p"))})</div>'
            )
        elif s.get("points") and not s.get("window_full"):
            drift_text += '<div class="muted">окно набирается</div>'
        rows.append(
            "<tr>"
            f"<td>{_esc(s['series'])}<div class=\"muted\">{_esc(s.get('model_version') or '—')}</div></td>"
            f"<td>{_esc(MODE_TEXT.get(s['mode'], s['mode']))}<div class=\"muted\">{s['points']} точек</div></td>"
            + _cell(_num(s.get("freshness_s"), 0, " с"), st["freshness"])
            + _cell(
                f"{_num(s.get('latency_p95_ms'), 1)}<div class=\"muted\">p50 {_num(s.get('latency_p50_ms'), 1)}</div>",
                st["latency"],
            )
            + _cell(_num(s.get("e2e_p95_ms"), 1), st["e2e"])
            + _cell(
                f"{_pct(s.get('gap_ratio'))}<div class=\"muted\">{s.get('gaps', 0)} шт., макс. {s.get('max_gap_steps', 0)}</div>",
                st["gaps"],
            )
            + _cell(f"W {s.get('warnings', 0)} / I {s.get('incidents', 0)}", st["alerts"])
            + _cell(drift_text, st["drift"])
            + f"<td>{status_pill(s['status'])}</td>"
            "</tr>"
        )
    return "".join(rows) or '<tr><td colspan="9" class="muted">Нет рядов: запустите pipeline</td></tr>'


def versions_html(versions: Sequence[Dict[str, Any]], is_admin: bool) -> str:
    rows: List[str] = []
    for v in versions:
        pilot = (v.get("metrics") or {}).get("pilot") or {}
        status = v.get("status")
        pill = {"active": "st-ok", "archived": "st-unknown", "candidate": "st-warn"}.get(status, "st-unknown")
        action = '<span class="muted">—</span>'
        if is_admin and status != "active":
            action = (
                f'<button class="ghost" type="button" data-activate="{_esc(v["model_version"])}">'
                "Сделать активной</button>"
            )
        rows.append(
            "<tr>"
            f'<td class="mono">{_esc(v["model_version"])}</td>'
            f'<td class="mono">{_esc(v["data_version"])}<div class="muted">NAB {_esc((v.get("nab_commit") or "—")[:10])}</div></td>'
            f'<td class="mono">{_esc(v["code_version"])}</td>'
            f"<td>{_esc(_ts(v.get('trained_at')))}</td>"
            f"<td>{_num(pilot.get('f1'), 3)}<div class=\"muted\">P {_num(pilot.get('precision'), 2)} · R {_num(pilot.get('recall'), 2)}</div></td>"
            f'<td><span class="pill {pill}">{_esc(status)}</span></td>'
            f"<td>{action}</td>"
            "</tr>"
        )
    return "".join(rows) or '<tr><td colspan="7" class="muted">Реестр пуст: запустите pipeline</td></tr>'


EVENT_KIND = {"MONITOR": "warn", "MODEL": "ok", "STREAM": "unknown"}


def events_html(events: Sequence[Dict[str, Any]]) -> str:
    rows = [
        "<tr>"
        f"<td>{_esc(_ts(e.get('created_at')))}</td>"
        f'<td><span class="pill st-{EVENT_KIND.get(e.get("entry_type"), "unknown")}">{_esc(e.get("entry_type"))}</span></td>'
        f"<td>{_esc(e.get('message'))}</td>"
        "</tr>"
        for e in events
    ]
    return "".join(rows) or '<tr><td colspan="3" class="muted">Событий пока нет</td></tr>'


def stream_controls_html(stream: Dict[str, Any], is_admin: bool) -> str:
    if not is_admin:
        return ""
    if not stream["series"]:
        return '<span class="muted">Поток не запускался: <code>docker compose up -d stream</code></span>'
    if stream["paused"]:
        return '<button type="button" data-stream="resume">Продолжить поток</button>'
    return '<button class="ghost" type="button" data-stream="pause">Пауза потока</button>'


def partials(overview: Dict[str, Any], versions: Sequence[Dict[str, Any]], events: Sequence[Dict[str, Any]], is_admin: bool) -> Dict[str, Any]:
    return {
        "tiles": tiles_html(overview),
        "series_rows": series_rows_html(overview),
        "versions": versions_html(versions, is_admin),
        "events": events_html(events),
        "stream_controls": stream_controls_html(overview["stream"], is_admin),
        "status": overview["status"],
        "status_pill": status_pill(overview["status"]),
        "scope_text": SCOPE_TEXT.get(overview.get("scope"), SCOPE_TEXT["test"]),
        "generated_at": overview.get("generated_at"),
    }


def monitoring_html(
    user: Dict[str, Any],
    overview: Dict[str, Any],
    versions: Sequence[Dict[str, Any]],
    events: Sequence[Dict[str, Any]],
    is_admin: bool,
) -> str:
    parts = partials(overview, versions, events, is_admin)
    th = overview["thresholds"]
    return render_template(
        "monitoring.html",
        user_name=_esc(user.get("full_name") or user.get("login")),
        role=_esc({"operator": "дежурный", "admin": "администратор"}.get(str(user.get("role")), user.get("role"))),
        sandbox_nav='<a href="/sandbox">Песочница</a>' if is_admin else "",
        status_pill=parts["status_pill"],
        tiles=parts["tiles"],
        series_rows=parts["series_rows"],
        versions=parts["versions"],
        events=parts["events"],
        stream_controls=parts["stream_controls"],
        window_days=_num(overview["window_days"], 0),
        scope_text=_esc(parts["scope_text"]),
        thresholds=_esc(
            f"p95 решения {th['latency_p95_ms']['warn']}/{th['latency_p95_ms']['alert']} мс · "
            f"пропуски {th['gap_ratio']['warn']:.0%}/{th['gap_ratio']['alert']:.0%} · "
            f"тревог за окно {th['alerts_window']['warn']}/{th['alerts_window']['alert']} · "
            f"PSI value {th['psi_value']['warn']}/{th['psi_value']['alert']}, "
            f"evidence {th['psi_evidence']['warn']}/{th['psi_evidence']['alert']} · "
            f"свежесть {th['freshness_s']['warn']}/{th['freshness_s']['alert']} с"
        ),
    )
