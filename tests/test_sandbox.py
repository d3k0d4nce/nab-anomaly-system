import numpy as np
import pandas as pd
import pytest

from backend.analytics.data_loader import split_ranges
from backend.analytics.sandbox import (
    SCENARIO_ORDER,
    aggregate_sandbox,
    apply_scenario,
    render_report,
    run_sandbox,
    sandbox_settings,
    synthetic_series,
)
from backend.core.config import load_config


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def base(cfg):
    series = synthetic_series()
    return series, split_ranges(series.index, cfg["split"])


@pytest.fixture(scope="module")
def payload(cfg, base):
    series, ranges = base
    return run_sandbox(cfg, series, 300, ranges)


def test_scenario_injections_are_faithful(cfg, base):
    series, ranges = base
    settings = sandbox_settings(cfg)
    lo, hi = ranges["test"]
    original = series.to_numpy(dtype=float)

    spike = apply_scenario(series, 300, ranges, "load_spike", settings["scenarios"]["load_spike"], 0.6)
    start, end = spike.window
    assert lo <= start < end <= hi
    assert spike.affected.sum() == end - start
    assert np.all(spike.values[start:end] > original[start:end])
    assert np.allclose(spike.values[:start], original[:start])

    gap = apply_scenario(series, 300, ranges, "series_gap", settings["scenarios"]["series_gap"], 0.6)
    start, end = gap.window
    assert int(np.isnan(gap.values[start:end]).sum()) == end - start
    assert np.allclose(gap.values[:start], original[:start])

    scale = apply_scenario(series, 300, ranges, "scale_shift", settings["scenarios"]["scale_shift"], 0.6)
    start, end = scale.window
    factor = settings["scenarios"]["scale_shift"]["factor"]
    assert np.allclose(scale.values[start:end], original[start:end] * factor)
    assert np.allclose(scale.values[:start], original[:start])

    unknown = apply_scenario(
        series, 300, ranges, "unknown_failure", settings["scenarios"]["unknown_failure"], 0.6
    )
    start, end = unknown.window
    delta = unknown.values[start:end] - original[start:end]
    assert np.isclose(float(np.mean(delta)), 0.0, atol=1e-6)
    assert float(np.std(unknown.values[start:end])) > float(np.std(original[start:end]))


def test_sandbox_settings_defaults_and_overrides(cfg):
    settings = sandbox_settings(cfg)
    assert settings["base_series"] == "art_daily_small_noise"
    assert set(SCENARIO_ORDER) <= set(settings["scenarios"])
    custom = sandbox_settings(
        {
            "sandbox": {
                "base_series": "custom",
                "scenarios": {"load_spike": {"length_steps": 5}},
            }
        }
    )
    assert custom["base_series"] == "custom"
    assert custom["scenarios"]["load_spike"]["length_steps"] == 5
    assert custom["scenarios"]["load_spike"]["sigma_factor"] == 3.0


def test_sandbox_runs_all_scenarios(payload):
    results = payload["results"]
    fractions = payload["settings"]["trial_fractions"]
    assert len(fractions) == payload["settings"]["trials"]
    assert {r["scenario"] for r in results} == set(SCENARIO_ORDER)
    assert len(results) == len(SCENARIO_ORDER) * len(fractions)
    assert [s["scenario"] for s in payload["scenarios"]] == list(SCENARIO_ORDER)
    assert payload["aggregate"]["scenarios"] == len(SCENARIO_ORDER)
    assert payload["aggregate"]["trials"] == len(results)
    for row in results:
        assert {
            "detected",
            "verified",
            "alerts",
            "operator_minutes",
            "error_cost_units",
            "trial",
            "fraction",
            "peak_evidence",
            "peak_probability",
        } <= set(row)
        assert row["gap_status"] in ("ok", "warn", "alert", "unknown")
        assert row["psi_status"] in ("ok", "warn", "alert", "unknown")


def test_sandbox_verifies_anomalies_and_gap_monitor(payload):
    summaries = {row["scenario"]: row for row in payload["scenarios"]}
    agg = payload["aggregate"]
    assert agg["anomaly_detected"] == agg["anomaly_trials"]
    assert agg["verified_scenarios"] >= 3
    for key in ("load_spike", "scale_shift", "unknown_failure"):
        assert summaries[key]["detected"] == summaries[key]["trials"]
        assert summaries[key]["detection_rate"] == 1.0
    gap = summaries["series_gap"]
    assert gap["gap_status"] in ("warn", "alert")
    assert gap["gap_ratio_max"] > 0
    assert gap["detected"] == 0


def test_operator_workload_matches_alert_minutes(cfg, payload):
    settings = sandbox_settings(cfg)
    check = float(settings["operator_check_minutes"])
    response = {
        "WARNING": float(cfg["actions"]["response_warning_min"]),
        "INCIDENT": float(cfg["actions"]["response_incident_min"]),
    }
    for row in payload["results"]:
        expected = sum(response[action] + check for action in row["alert_actions"])
        if row["scenario"] == "series_gap" and row["gap_review_minutes"]:
            expected += row["gap_review_minutes"]
        assert np.isclose(row["operator_minutes"], expected)


def test_aggregate_sums_rows():
    row = {
        "scenario": "load_spike",
        "title": "Всплеск нагрузки",
        "verified": True,
        "kind": "anomaly",
        "detected": True,
        "latency_points": 3,
        "alerts": 1,
        "true_alerts": 1,
        "false_alerts": 0,
        "operator_minutes": 17.0,
        "wasted_minutes": 0.0,
        "error_cost_units": 0.0,
        "handling_cost_units": 2.0,
        "total_cost_units": 2.0,
    }
    gap = {
        **row,
        "scenario": "series_gap",
        "title": "Разрыв ряда",
        "verified": True,
        "kind": "data_quality",
        "detected": False,
        "latency_points": None,
        "alerts": 0,
        "true_alerts": 0,
        "false_alerts": 0,
        "operator_minutes": 10.0,
        "handling_cost_units": 0.0,
        "total_cost_units": 0.0,
    }
    agg = aggregate_sandbox([row, gap])
    assert agg["scenarios"] == 2
    assert agg["verified"] == 2
    assert agg["anomaly_detected"] == 1
    assert agg["alerts"] == 1
    assert agg["operator_minutes"] == 27.0
    assert agg["total_cost_units"] == 2.0
    assert agg["mean_latency_points"] == 3.0


def test_report_renders_scenarios(payload):
    text = render_report(payload)
    for title in ("Всплеск нагрузки", "Разрыв ряда", "Сдвиг масштаба", "Неизвестный тип сбоя"):
        assert title in text
    assert "Труд дежурного" in text
    assert "Стоимость ошибок" in text
