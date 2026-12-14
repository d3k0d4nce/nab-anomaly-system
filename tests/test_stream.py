import os
import time

import pandas as pd
import pytest

from backend.services import stream as st


def test_shift_is_whole_weeks_past_latest_point():
    test_start = pd.Timestamp("2014-03-10 00:00")
    latest = pd.Timestamp("2014-03-20 12:00")
    shift = st.replay_shift(test_start, latest, 300)
    assert shift % st.WEEK_SECONDS == 0
    assert test_start + pd.Timedelta(seconds=shift) > latest
    assert test_start + pd.Timedelta(seconds=shift - st.WEEK_SECONDS) <= latest


def test_shift_without_stored_data_is_one_week():
    assert st.replay_shift(pd.Timestamp("2014-01-01"), None, 300) == st.WEEK_SECONDS


def test_shift_is_aligned_to_step():
    shift = st.replay_shift(pd.Timestamp("2014-01-01"), pd.Timestamp("2014-01-02"), 7 * 86400 // 3 + 1)
    assert shift % (7 * 86400 // 3 + 1) == 0


def test_settings_default_to_benchmark_series(monkeypatch):
    for var in ("NAB_STREAM_SERIES", "NAB_STREAM_INTERVAL", "NAB_STREAM_DROP_PROB", "NAB_STREAM_HEARTBEAT"):
        monkeypatch.delenv(var, raising=False)
    cfg = {"benchmark": [{"name": "a"}, {"name": "b"}], "stream": {"interval_seconds": 2}}
    s = st.stream_settings(cfg)
    assert s["series"] == ["a", "b"]
    assert s["interval_seconds"] == 2.0
    assert s["drop_probability"] == 0.0


def test_settings_env_overrides(monkeypatch):
    monkeypatch.setenv("NAB_STREAM_SERIES", "x, y")
    monkeypatch.setenv("NAB_STREAM_INTERVAL", "0.2")
    monkeypatch.setenv("NAB_STREAM_DROP_PROB", "0.05")
    s = st.stream_settings({"benchmark": [{"name": "a"}]})
    assert s["series"] == ["x", "y"]
    assert s["interval_seconds"] == 0.2
    assert s["drop_probability"] == 0.05


def test_heartbeat_age(tmp_path):
    path = tmp_path / "hb"
    assert st.heartbeat_age(str(path)) is None
    path.write_text("x")
    assert 0 <= st.heartbeat_age(str(path)) < 5
    old = time.time() - 120
    os.utime(path, (old, old))
    assert st.heartbeat_age(str(path)) >= 119


class FakeService:
    def __init__(self, fail_with=None):
        self.cfg = {"benchmark": []}
        self.calls = []
        self.fail_with = fail_with

    def process_point(self, name, ts, value, persist, runtime, split):
        if self.fail_with:
            raise self.fail_with
        self.calls.append((name, ts, value, split))
        return {"series": name, "timestamp": ts.isoformat()}


def item(n=5):
    points = [(ts, float(i)) for i, ts in enumerate(pd.date_range("2014-01-01", periods=n, freq="300s"))]
    return st.StreamSeries(name="s", series_id=1, step=300, test=points, shift=st.WEEK_SECONDS)


def test_emit_sends_shifted_point_as_live():
    service = FakeService()
    worker = st.StreamWorker(service, ["s"])
    it = item()
    worker._emit(it)
    name, ts, value, split = service.calls[0]
    assert ts == pd.Timestamp("2014-01-08 00:00")
    assert (value, split, it.cursor, it.emitted) == (0.0, "live", 1, 1)
    assert it.e2e_p95 is not None


def test_emit_drops_points_by_probability():
    service = FakeService()
    worker = st.StreamWorker(service, ["s"], drop_probability=0.5, seed=1)
    it = item(200)
    for _ in range(200):
        worker._emit(it)
    assert it.dropped + it.emitted == 200
    assert 60 < it.dropped < 140
    assert len(service.calls) == it.emitted


def test_emit_skips_points_already_processed():
    worker = st.StreamWorker(FakeService(ValueError("Наблюдение с такой меткой времени уже обработано")), ["s"])
    it = item()
    assert worker._emit(it) is None
    assert (it.cursor, it.emitted) == (1, 0)


def test_emit_propagates_other_errors():
    worker = st.StreamWorker(FakeService(ValueError("Unknown series")), ["s"])
    with pytest.raises(ValueError, match="Unknown"):
        worker._emit(item())


def test_drop_probability_is_validated():
    with pytest.raises(ValueError):
        st.StreamWorker(FakeService(), ["s"], drop_probability=1.0)
