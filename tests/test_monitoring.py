from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from backend.analytics.drift import build_reference
from backend.services import monitoring as mon

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
S = mon.settings({})


def rows(n=100, step=300, start="2014-01-01", skip=(), action_at=None, value=lambda i: float(i % 10)):
    out = []
    for i, ts in enumerate(pd.date_range(start, periods=n, freq=f"{step}s")):
        if i in skip:
            continue
        out.append(
            {
                "ts": ts,
                "value": value(i),
                "is_imputed": False,
                "latency_ms": 1 + (i % 3),
                "evidence": float(i % 5),
                "action": (action_at or {}).get(i, "SKIP"),
                "decided_at": NOW - timedelta(seconds=n - i),
                "model_version": "model-abc",
            }
        )
    return out


def refs():
    return {
        "value": build_reference([float(i % 10) for i in range(2000)]),
        "evidence": build_reference([float(i % 5) for i in range(2000)]),
    }


def test_settings_merge_user_thresholds_over_defaults():
    s = mon.settings({"monitoring": {"window_days": 2, "thresholds": {"psi_value": {"alert": 0.5}}}})
    assert s["window_days"] == 2
    assert s["thresholds"]["psi_value"] == {"warn": 0.10, "alert": 0.5}
    assert s["thresholds"]["gap_ratio"] == mon.DEFAULTS["thresholds"]["gap_ratio"]


def test_level_and_worst():
    rule = {"warn": 1, "alert": 2}
    assert mon.level(None, rule) == "unknown"
    assert mon.level(0.5, rule) == "ok"
    assert mon.level(1, rule) == "warn"
    assert mon.level(5, rule) == "alert"
    assert mon.worst(["ok", "unknown", "warn"]) == "warn"
    assert mon.worst([]) == "unknown"


def test_healthy_live_window_is_ok():
    m = mon.window_metrics(rows(), 300, refs(), NOW, "live", S, e2e_p95_ms=12.0)
    assert m["gaps"] == 0 and m["gap_ratio"] == 0.0
    assert m["latency_p95_ms"] == 3.0
    assert m["freshness_s"] == 1.0
    assert m["psi_value"] < 0.1 and m["psi_evidence"] < 0.1
    assert m["model_version"] == "model-abc"
    assert m["status"] == "ok", m["statuses"]


def test_dropped_points_are_counted_as_gaps():
    m = mon.window_metrics(rows(skip={10, 11, 12, 50}), 300, refs(), NOW, "live", S)
    assert m["expected_points"] == 100
    assert m["gaps"] == 4
    assert m["max_gap_steps"] == 3
    assert m["statuses"]["gaps"] == "warn"


def test_null_and_imputed_points_count_as_gaps():
    data = rows(n=50)
    data[3]["value"] = None
    data[4]["is_imputed"] = True
    m = mon.window_metrics(data, 300, {}, NOW, "test", S)
    assert m["gaps"] == 2


def test_alert_volume_over_budget():
    m = mon.window_metrics(
        rows(action_at={10: "WARNING", 20: "INCIDENT", 30: "WARNING", 40: "INCIDENT"}),
        300, {}, NOW, "live", S,
    )
    assert (m["warnings"], m["incidents"], m["alerts_window"]) == (2, 2, 4)
    assert m["statuses"]["alerts"] == "alert"


def test_shifted_values_raise_drift_alert():
    m = mon.window_metrics(rows(value=lambda i: 100.0 + i % 10), 300, refs(), NOW, "live", S)
    assert m["psi_value"] > 0.25
    assert m["ks_value"] > 0.5
    assert m["statuses"]["drift"] == "alert"


def test_drift_needs_minimum_points_and_reference():
    assert mon.window_metrics(rows(n=10), 300, refs(), NOW, "live", S)["psi_value"] is None  # < drift_min_points
    assert mon.window_metrics(rows(), 300, {}, NOW, "live", S)["statuses"]["drift"] == "unknown"


def test_stale_stream_alerts_on_freshness():
    data = rows()
    for r in data:
        r["decided_at"] = NOW - timedelta(minutes=10)
    assert mon.window_metrics(data, 300, {}, NOW, "live", S)["statuses"]["freshness"] == "alert"


def test_batch_mode_has_no_stream_monitors():
    m = mon.window_metrics(rows(), 300, {}, NOW, "test", S, e2e_p95_ms=99999)
    assert m["freshness_s"] is None
    assert m["statuses"]["freshness"] == "unknown"
    assert m["statuses"]["e2e"] == "unknown"


def test_empty_window_is_unknown():
    m = mon.window_metrics([], 300, refs(), NOW, "live", S)
    assert m["status"] == "unknown"
    assert m["points"] == 0


def test_stream_summary_states():
    fresh = {"heartbeat_at": NOW - timedelta(seconds=2), "paused": False, "emitted": 5, "dropped": 1, "loop_no": 0}
    assert mon.stream_summary({}, NOW, 0, S)["state"] == "не запускался"
    running = mon.stream_summary({"a": fresh}, NOW, 60, S)
    assert running["state"] == "работает" and running["status"] == "ok"
    assert running["emitted"] == 5 and running["dropped"] == 1
    paused = mon.stream_summary({"a": {**fresh, "paused": True}}, NOW, 0, S)
    assert paused["state"] == "на паузе" and paused["status"] == "warn"
    stale = mon.stream_summary({"a": {**fresh, "heartbeat_at": NOW - timedelta(hours=1)}}, NOW, 0, S)
    assert stale["state"] == "остановлен" and stale["status"] == "alert"


def test_transitions_log_degradation_and_recovery_only():
    item = {"series": "s", "statuses": {"drift": "alert", "gaps": "ok", "latency": "ok"},
            "psi_value": 0.4, "psi_evidence": 0.1, "gaps": 0, "expected_points": 10,
            "latency_p95_ms": 2}
    previous = {"s": {"drift": "ok", "gaps": "warn", "latency": "unknown"}}
    messages = mon.transitions(previous, [item])
    assert len(messages) == 2
    assert any("дрейф распределения ok → alert" in m for m in messages)
    assert any("пропуски warn → ok" in m for m in messages)
    assert mon.transitions({"s": dict(item["statuses"])}, [item]) == []


def test_prometheus_exposition():
    item = {"series": 's"1', "mode": "live", **mon.window_metrics(rows(), 300, refs(), NOW, "live", S)}
    overview = {
        "model": {"model_version": "model-a", "data_version": "data-b", "code_version": "code-c"},
        "stream": mon.stream_summary({}, NOW, 0, S),
        "series": [item],
    }
    text = mon.render_prometheus(overview)
    assert 'nab_model_info{model_version="model-a",data_version="data-b",code_version="code-c"} 1' in text
    assert '# TYPE nab_drift_psi gauge' in text
    assert 'series="s\\"1"' in text
    assert "nab_monitor_status" in text
    assert "None" not in text and "nan" not in text.lower()
    for line in text.strip().splitlines():
        if not line.startswith("#"):
            float(line.rsplit(" ", 1)[1])


def test_drift_waits_for_a_full_window():
    partial = mon.window_metrics(rows(n=100), 300, refs(), NOW, "live", S, window_points=288)
    assert partial["window_full"] is False
    assert partial["psi_value"] is None
    assert partial["statuses"]["drift"] == "unknown"
    full = mon.window_metrics(rows(n=288), 300, refs(), NOW, "live", S, window_points=288)
    assert full["window_full"] is True
    assert full["psi_value"] is not None


def test_evidence_drift_uses_its_own_wider_bands():
    # Evidence PSI around 0.15 is noise for an autocorrelated score: OK, not WARN.
    ev_ref = build_reference([float(i % 5) for i in range(2000)])
    data = rows(value=lambda i: float(i % 10))
    for i, r in enumerate(data):
        r["evidence"] = 4.0 if i % 4 == 0 else float(i % 5)
    m = mon.window_metrics(data, 300, {"value": refs()["value"], "evidence": ev_ref}, NOW, "live", S)
    assert 0.10 <= m["psi_evidence"] < 0.25
    assert m["statuses"]["drift"] == "ok"
    assert m["drift_score"] == round(max(m["psi_value"] / 0.25, m["psi_evidence"] / 0.50), 4)


def test_longest_gap_counts_null_runs_on_regular_grid():
    data = rows(n=60)
    for i in (20, 21, 22, 23, 24):
        data[i]["value"] = None
    m = mon.window_metrics(data, 300, {}, NOW, "test", S)
    assert m["gaps"] == 5
    assert m["max_gap_steps"] == 5


def test_transition_text_has_no_none():
    item = {"series": "s", "statuses": {"drift": "warn"}, "psi_value": None, "psi_evidence": 0.3}
    (message,) = mon.transitions({}, [item])
    assert "None" not in message and "—" in message


def test_window_does_not_span_the_replay_seam():
    # Loop N ends on 2014-01-06; loop N+1 replays the same segment one week
    # later. The 400-step hole between them is the replay, not lost data.
    old = rows(n=200, start="2014-01-05")
    new = rows(n=88, start="2014-01-07 08:25")
    loop_start = pd.Timestamp("2014-01-01")
    shift = int((pd.Timestamp("2014-01-07 08:25") - loop_start).total_seconds())
    window = mon.current_replay_loop(old + new, loop_start, shift)
    assert window == new
    m = mon.window_metrics(window, 300, refs(), NOW, "live", S, window_points=288)
    assert m["gaps"] == 0 and m["statuses"]["gaps"] == "ok"
    assert m["window_full"] is False and m["statuses"]["drift"] == "unknown"


def test_replay_seam_cut_needs_stream_state():
    data = rows(n=10)
    assert mon.current_replay_loop(data, None, 3600) == data
    assert mon.current_replay_loop(data, pd.Timestamp("2014-01-01"), None) == data


def test_unknown_status_does_not_reset_transition_memory():
    # drift: alert -> unknown (window refilling after a seam) -> alert again
    # is one ongoing condition, not a new event every replay loop.
    item = {"series": "s", "status": "unknown", "mode": "live", "statuses": {"drift": "unknown"}}

    class Conn:
        logged = []

    calls = []
    orig_insert, orig_log = mon.repo.insert_snapshots, mon.repo.insert_log
    mon.repo.insert_snapshots = lambda conn, snaps: None
    mon.repo.insert_log = lambda conn, a, b, kind, msg: calls.append(msg)
    try:
        memory = mon.record_snapshot(Conn(), {"series": [item]}, {"s": {"drift": "alert"}})
        assert memory == {"s": {"drift": "alert"}}
        back = dict(item, statuses={"drift": "alert"}, psi_value=0.3, psi_evidence=0.1)
        mon.record_snapshot(Conn(), {"series": [back]}, memory)
    finally:
        mon.repo.insert_snapshots, mon.repo.insert_log = orig_insert, orig_log
    assert calls == []
