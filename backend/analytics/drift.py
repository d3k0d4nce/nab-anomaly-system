"""Distribution drift between the training reference and a live window.

The reference is stored compactly (decile edges, bin shares and a quantile
sample) so the service can compare a window without the training data.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

import numpy as np
from scipy.stats import ks_2samp

# Floor for empty bins: without it ln(a/e) is infinite for a single empty bin.
PSI_EPS = 1e-4


def _finite(values: Iterable[float]) -> np.ndarray:
    arr = np.asarray(list(values) if not isinstance(values, np.ndarray) else values, dtype=float)
    return arr[np.isfinite(arr)]


def build_reference(values: Iterable[float], bins: int = 10, sample_size: int = 1000) -> Optional[Dict[str, Any]]:
    x = _finite(values)
    if x.size < bins * 5:
        return None
    # Deciles plus the reference range itself: values outside the training
    # range get their own bins, so a constant or narrow reference still
    # detects a shift instead of folding new values into the edge bins.
    inner = np.quantile(x, np.linspace(0, 1, bins + 1)[1:-1])
    edges = np.unique(np.concatenate([[x.min()], inner, [np.nextafter(x.max(), np.inf)]]))
    counts = np.bincount(np.searchsorted(edges, x, side="right"), minlength=edges.size + 1)
    sample = np.quantile(x, np.linspace(0, 1, min(sample_size, x.size)))
    return {
        "edges": [float(e) for e in edges],
        "probs": [float(c) / x.size for c in counts],
        "sample": [float(s) for s in sample],
        "n": int(x.size),
        "mean": float(np.mean(x)),
        "std": float(np.std(x)),
    }


def psi(reference: Dict[str, Any], values: Iterable[float]) -> Optional[float]:
    x = _finite(values)
    if x.size == 0:
        return None
    edges = np.asarray(reference["edges"], dtype=float)
    expected = np.asarray(reference["probs"], dtype=float)
    counts = np.bincount(np.searchsorted(edges, x, side="right"), minlength=edges.size + 1)
    actual = counts / x.size
    e = np.maximum(expected, PSI_EPS)
    a = np.maximum(actual, PSI_EPS)
    return float(np.sum((a - e) * np.log(a / e)))


def ks(reference: Dict[str, Any], values: Iterable[float]) -> Optional[Dict[str, float]]:
    x = _finite(values)
    if x.size < 2:
        return None
    result = ks_2samp(x, np.asarray(reference["sample"], dtype=float))
    return {"statistic": float(result.statistic), "pvalue": float(result.pvalue)}
