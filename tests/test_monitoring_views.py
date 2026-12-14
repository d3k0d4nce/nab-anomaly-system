from datetime import datetime, timedelta, timezone

import pandas as pd

from backend.services import monitoring as mon
from backend.web import monitoring_charts
from backend.web import monitoring_views as views

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
S = mon.settings({})


def overview(stream_states=None):
    rows = [
        {
            "ts": ts, "value": 1.0, "is_imputed": False, "latency_ms": 2, "evidence": 0.5,
            "action": "WARNING" if i == 3 else "SKIP", "decided_at": NOW, "model_version": "model-1",
        }
        for i, ts in enumerate(pd.date_range("2014-01-01", periods=60, freq="300s"))
    ]
    item = {"series": "s<1>", "criticality": 3, **mon.window_metrics(rows, 300, {}, NOW, "live", S, 15.0)}
    return {
        "generated_at": NOW.isoformat(),
        "window_days": 1,
        "thresholds": S["thresholds"],
        "model": {"model_version": "model-1", "data_version": "data-1", "code_version": "code-1", "f1": 0.9},
        "stream": mon.stream_summary(stream_states or {}, NOW, 5, S),
        "series": [item],
        "monitors": {name: item["statuses"][name] for name in mon.MONITORS},
        "live_alerts": {"WARNING": 1, "INCIDENT": 0},
        "status": item["status"],
    }


VERSIONS = [
    {"model_version": "model-1", "data_version": "data-1", "code_version": "code-1", "status": "active",
     "metrics": {"pilot": {"f1": 0.9, "precision": 1.0, "recall": 0.8}}, "trained_at": NOW, "nab_commit": "abc"},
    {"model_version": "model-0", "data_version": "data-0", "code_version": "code-0", "status": "archived",
     "metrics": {}, "trained_at": NOW - timedelta(days=1), "nab_commit": None},
]


def test_tiles_show_all_monitors_and_escape_names():
    html = views.tiles_html(overview())
    for label in ("Поток", "Модель", "Задержка p95", "Пропуски", "Тревоги за окно", "Дрейф PSI"):
        assert label in html
    assert "model-1" in html and "data-1" in html
    assert "<1>" not in html


def test_series_rows_render_metrics_and_status():
    html = views.series_rows_html(overview())
    assert "s&lt;1&gt;" in html
    assert "поток" in html
    assert "W 1 / I 0" in html
    assert "st-" in html


def test_only_admin_can_activate_non_active_versions():
    admin = views.versions_html(VERSIONS, is_admin=True)
    assert 'data-activate="model-0"' in admin
    assert 'data-activate="model-1"' not in admin
    assert "data-activate" not in views.versions_html(VERSIONS, is_admin=False)


def test_stream_controls_follow_state():
    fresh = {"heartbeat_at": NOW, "paused": False, "emitted": 1, "dropped": 0, "loop_no": 1}
    assert views.stream_controls_html(mon.stream_summary({}, NOW, 0, S), True).startswith('<span class="muted">')
    assert 'data-stream="pause"' in views.stream_controls_html(mon.stream_summary({"a": fresh}, NOW, 0, S), True)
    paused = mon.stream_summary({"a": {**fresh, "paused": True}}, NOW, 0, S)
    assert 'data-stream="resume"' in views.stream_controls_html(paused, True)
    assert views.stream_controls_html(paused, False) == ""


def test_events_and_empty_states():
    assert "Событий пока нет" in views.events_html([])
    html = views.events_html([{"created_at": NOW, "entry_type": "MONITOR", "message": "<b>x</b>"}])
    assert "&lt;b&gt;x&lt;/b&gt;" in html
    assert "Реестр пуст" in views.versions_html([], True)


def test_full_page_renders_template():
    html = views.monitoring_html({"login": "admin", "role": "admin"}, overview(), VERSIONS, [], True)
    assert "<!doctype html>" in html.lower()
    assert 'id="tiles"' in html and 'href="/metrics"' in html
    assert 'href="/sandbox"' in html
    operator_html = views.monitoring_html(
        {"login": "operator", "role": "operator"}, overview(), VERSIONS, [], False
    )
    assert 'href="/sandbox"' not in operator_html
    assert "$" not in html.replace("$$", "")


def test_trend_chart_renders_png_with_and_without_snapshots():
    assert monitoring_charts.render_trends([], S["thresholds"]).startswith(b"\x89PNG")
    snaps = [
        {"taken_at": NOW + timedelta(seconds=15 * i), "series_name": "s",
         "metrics": {"e2e_p95_ms": 10 + i, "gap_ratio": 0.0, "alerts_window": i % 2, "psi_max": 0.05}}
        for i in range(5)
    ]
    assert monitoring_charts.render_trends(snaps, S["thresholds"]).startswith(b"\x89PNG")


def test_tiles_use_live_scope_and_scope_note():
    data = overview()
    batch = {**data["series"][0], "series": "batch", "mode": "test", "psi_max": 9.9}
    data["series"].append(batch)
    data["scope"] = "live"
    assert "9.900" not in views.tiles_html(data)
    assert "по рядам потока" in views.partials(data, [], [], False)["scope_text"]
