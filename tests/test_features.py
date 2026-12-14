import numpy as np
import pandas as pd

from backend.analytics.features import (
    FEATURE_NAMES,
    FeatureContext,
    OnlineFeatureState,
    build_features,
    fill_missing_steps,
    fit_context,
)


def synthetic_series(n=2016, step=300):
    idx = pd.date_range("2020-01-01", periods=n, freq=f"{step}s")
    t = np.arange(n)
    daily = 0.5 * np.sin(2 * np.pi * t / 288)
    rng = np.random.default_rng(7)
    values = 10 + daily + rng.normal(0, 0.1, n)
    return pd.Series(values, index=idx)


def test_build_features_columns_and_finiteness():
    series = synthetic_series()
    mask = np.zeros(len(series), dtype=bool)
    mask[:1000] = True
    ctx = fit_context(series, 300, mask)
    frame = build_features(series, 300, ctx)
    assert list(frame.columns) == FEATURE_NAMES
    assert np.isfinite(frame.values).all()


def test_online_state_matches_shape_and_warmup():
    series = synthetic_series()
    mask = np.zeros(len(series), dtype=bool)
    mask[:1000] = True
    ctx = fit_context(series, 300, mask)
    state = OnlineFeatureState(ctx)
    first = state.update(series.index[0], float(series.iloc[0]))
    assert all(v == 0.0 for v in first.values())
    for i in range(1, 700):
        last = state.update(series.index[i], float(series.iloc[i]))
    assert set(last) == set(FEATURE_NAMES)
    assert all(np.isfinite(list(last.values())))


def small_ctx(period=24):
    return FeatureContext(period=period, short=12, g=1.0, gd=1.0, seasonal_days=2)


def fed_state(n, period=24, step=300, keep=0):
    state = OnlineFeatureState(small_ctx(period), keep=keep)
    idx = pd.date_range("2020-01-01", periods=n, freq=f"{step}s")
    for i, ts in enumerate(idx):
        state.update(ts, float(i % period))
    return state, idx


def test_history_is_trimmed_in_whole_periods_without_changing_features():
    period = 24
    trimmed = OnlineFeatureState(small_ctx(period))
    full = OnlineFeatureState(small_ctx(period), keep=10_000)
    idx = pd.date_range("2020-01-01", periods=600, freq="300s")
    rng = np.random.default_rng(1)
    for ts in idx:
        v = float(rng.normal())
        a, b = trimmed.update(ts, v), full.update(ts, v)
    assert a == b
    assert len(trimmed.values) < (2 + 2) * period + period + 1
    assert len(full.values) == 600


def test_keep_never_drops_below_requested_history():
    state, _ = fed_state(500, keep=200)
    assert len(state.values) >= 200


def test_no_gap_fills_nothing():
    state, idx = fed_state(30)
    info = fill_missing_steps(state, idx[-1] + pd.Timedelta(seconds=300), 1.0, 300)
    assert info == {"gap_steps": 0, "filled_steps": 0, "fill_method": None}
    assert len(state.values) == 30


def test_empty_state_has_no_gap():
    state = OnlineFeatureState(small_ctx())
    info = fill_missing_steps(state, pd.Timestamp("2020-01-01"), 1.0, 300)
    assert info["gap_steps"] == 0


def test_short_gap_is_interpolated_linearly():
    state, idx = fed_state(30)
    last = state.values[-1]
    ts = idx[-1] + pd.Timedelta(seconds=300 * 3)
    info = fill_missing_steps(state, ts, last + 3.0, 300)
    assert info == {"gap_steps": 2, "filled_steps": 2, "fill_method": "linear"}
    assert state.values[-2:] == [last + 1.0, last + 2.0]
    assert state.timestamps[-1] == ts - pd.Timedelta(seconds=300)


def test_long_gap_keeps_seasonal_phase():
    period = 24
    state, idx = fed_state(100, period=period)
    ts = idx[-1] + pd.Timedelta(seconds=300 * 11)
    info = fill_missing_steps(state, ts, 0.0, 300)
    assert info["fill_method"] == "seasonal"
    assert info["filled_steps"] == 10
    # Each filled slot repeats the value one period earlier: i % period pattern.
    assert state.values[-10:] == [float((100 + k) % period) for k in range(10)]


def test_very_long_gap_is_shortened_by_whole_periods():
    period = 24
    state, idx = fed_state(100, period=period)
    gap = 10 * period + 5
    ts = idx[-1] + pd.Timedelta(seconds=300 * (gap + 1))
    before = len(state.values)
    info = fill_missing_steps(state, ts, 0.0, 300)
    assert info["gap_steps"] == gap
    assert info["filled_steps"] <= (2 + 1) * period
    assert info["filled_steps"] % period == gap % period
    assert state.timestamps[-1] == ts - pd.Timedelta(seconds=300)
    assert len(state.values) - before <= info["filled_steps"]
