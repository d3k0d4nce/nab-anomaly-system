import numpy as np

from backend.analytics.drift import build_reference, ks, psi


def test_reference_bins_cover_all_points():
    ref = build_reference(np.arange(1000, dtype=float))
    # 9 deciles + the reference min and max -> 12 bins, outer ones empty.
    assert len(ref["edges"]) == 11
    assert ref["probs"][0] == 0.0 and ref["probs"][-1] == 0.0
    assert abs(sum(ref["probs"]) - 1.0) < 1e-9
    assert ref["n"] == 1000


def test_reference_needs_enough_points():
    assert build_reference([1.0, 2.0, 3.0]) is None


def test_reference_ignores_non_finite_values():
    values = list(np.arange(100, dtype=float)) + [np.nan, np.inf]
    assert build_reference(values)["n"] == 100


def test_same_distribution_has_small_psi_and_ks():
    rng = np.random.default_rng(42)
    ref = build_reference(rng.normal(0, 1, 5000))
    window = rng.normal(0, 1, 288)
    assert psi(ref, window) < 0.1
    assert ks(ref, window)["statistic"] < 0.1


def test_shifted_distribution_has_large_psi_and_ks():
    rng = np.random.default_rng(42)
    ref = build_reference(rng.normal(0, 1, 5000))
    window = rng.normal(2, 1, 288)
    assert psi(ref, window) > 0.25
    assert ks(ref, window)["statistic"] > 0.5


def test_constant_reference_does_not_crash():
    ref = build_reference(np.zeros(500))
    assert len(ref["edges"]) == 2
    assert psi(ref, np.zeros(10)) == 0.0
    assert psi(ref, np.ones(10)) > 0.25


def test_empty_window_returns_none():
    ref = build_reference(np.arange(100, dtype=float))
    assert psi(ref, []) is None
    assert ks(ref, [1.0]) is None
