"""Compatibility imports for detector artifacts created before the package refactor."""

from .analytics.detector import (
    AnomalyDetector,
    Calibrator,
    DetectorParams,
    EvidenceModel,
    TailModel,
)

__all__ = [
    "AnomalyDetector",
    "Calibrator",
    "DetectorParams",
    "EvidenceModel",
    "TailModel",
]
