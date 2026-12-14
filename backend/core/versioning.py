"""Content-addressed versions of the dataset and of the trained detectors.

The same NAB files, labels, split, detection config and analytics code always
produce the same `data-…` / `model-…` identifiers, so a version names exactly
what it was trained on and a retrain on unchanged inputs is recognisable.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

BACKEND_DIR = Path(__file__).resolve().parents[1]
# Code that changes what a detector decides. Web/API code is deliberately
# excluded: a dashboard tweak must not invalidate the model version.
MODEL_CODE_FILES = (
    "analytics/data_loader.py",
    "analytics/features.py",
    "analytics/detector.py",
    "analytics/actions.py",
)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _short_hash(payload: Any, prefix: str) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return f"{prefix}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:10]}"


def nab_commit(raw_dir: str | Path) -> Optional[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(raw_dir), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def build_data_manifest(cfg: Dict[str, Any], entries: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    raw = Path(cfg["paths"]["nab_raw"])
    files: List[Dict[str, Any]] = []
    for entry in sorted(entries, key=lambda e: e["path"]):
        path = raw / "data" / entry["path"]
        with open(path, "rb") as fh:
            rows = max(0, sum(1 for _ in fh) - 1)
        files.append(
            {
                "series": entry["name"],
                "path": entry["path"],
                "sha256": sha256_file(path),
                "rows": rows,
            }
        )
    label_files = [raw / "labels" / "combined_windows.json"] + [
        Path(p) for p in sorted(glob.glob(str(raw / "labels" / "raw" / "*.json")))
    ]
    labels = [
        {"path": str(p.relative_to(raw)), "sha256": sha256_file(p)} for p in label_files
    ]
    split = {k: float(v) for k, v in cfg["split"].items()}
    version = _short_hash(
        {
            "files": [(f["path"], f["sha256"]) for f in files],
            "labels": [(l["path"], l["sha256"]) for l in labels],
            "split": split,
        },
        "data",
    )
    return {
        "data_version": version,
        "source": "NAB",
        "nab_commit": nab_commit(raw),
        "files": files,
        "labels": labels,
        "split": split,
        "rows_total": sum(f["rows"] for f in files),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def code_version() -> str:
    digest = hashlib.sha256()
    for rel in MODEL_CODE_FILES:
        digest.update(rel.encode("utf-8"))
        digest.update((BACKEND_DIR / rel).read_bytes())
    return f"code-{digest.hexdigest()[:10]}"


def model_config_snapshot(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "seed": cfg.get("project", {}).get("seed"),
        "split": cfg["split"],
        "detection": cfg["detection"],
        "actions": cfg["actions"],
    }


def model_version_id(data_version: str, cfg: Dict[str, Any], code: Optional[str] = None) -> str:
    return _short_hash(
        {
            "data_version": data_version,
            "config": model_config_snapshot(cfg),
            "code": code or code_version(),
        },
        "model",
    )


def models_dir(cfg: Dict[str, Any]) -> Path:
    return Path(cfg["paths"]["artifacts"]) / "models"


def active_dir(cfg: Dict[str, Any]) -> Path:
    """Detectors the services load: a copy of the active model version."""
    return Path(cfg["paths"]["artifacts"]) / "detectors"


def version_dir(cfg: Dict[str, Any], model_version: str) -> Path:
    if not model_version or "/" in model_version or model_version.startswith("."):
        raise ValueError(f"Некорректная версия модели: {model_version!r}")
    return models_dir(cfg) / model_version


def archive_detector(cfg: Dict[str, Any], model_version: str, detector_path: str | Path) -> Dict[str, str]:
    target_dir = version_dir(cfg, model_version)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / Path(detector_path).name
    shutil.copy2(detector_path, target)
    return {"file": target.name, "sha256": sha256_file(target)}


def write_manifest(cfg: Dict[str, Any], model_version: str, manifest: Dict[str, Any]) -> Path:
    path = version_dir(cfg, model_version) / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path


def read_manifest(cfg: Dict[str, Any], model_version: str) -> Dict[str, Any]:
    path = version_dir(cfg, model_version) / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def activate_files(cfg: Dict[str, Any], model_version: str) -> List[str]:
    """Copy the archived detectors of a version into the active slot.

    Each file is copied to a temporary name and renamed, so a running stream
    never reads a half-written pickle. Integrity is checked against the
    manifest before anything is replaced.
    """
    source = version_dir(cfg, model_version)
    manifest = read_manifest(cfg, model_version)
    expected = {
        name: info["sha256"] for name, info in manifest.get("series", {}).items()
    }
    if not expected:
        raise ValueError(f"В манифесте {model_version} нет детекторов")
    for name, sha in expected.items():
        path = source / f"{name}.pkl"
        if not path.exists() or sha256_file(path) != sha:
            raise ValueError(f"Артефакт {path.name} версии {model_version} повреждён или отсутствует")
    target = active_dir(cfg)
    target.mkdir(parents=True, exist_ok=True)
    activated: List[str] = []
    for name in sorted(expected):
        tmp = target / f".{name}.pkl.tmp"
        shutil.copy2(source / f"{name}.pkl", tmp)
        os.replace(tmp, target / f"{name}.pkl")
        activated.append(name)
    return activated
