import json

import pytest

from backend.core import versioning


def fake_cfg(tmp_path):
    raw = tmp_path / "NAB"
    (raw / "data" / "cat").mkdir(parents=True)
    (raw / "labels" / "raw").mkdir(parents=True)
    (raw / "data" / "cat" / "a.csv").write_text("timestamp,value\n2020-01-01,1\n2020-01-02,2\n")
    (raw / "labels" / "combined_windows.json").write_text("{}")
    (raw / "labels" / "raw" / "x.json").write_text("{}")
    return {
        "paths": {"nab_raw": str(raw), "artifacts": str(tmp_path / "artifacts")},
        "split": {"train": 0.3, "validation": 0.3, "test": 0.4},
        "project": {"seed": 42},
        "detection": {"warning_evidence": 5.0, "risk_thresholds": {1: {"warning": 7.0}}},
        "actions": {"cost_miss": 10},
    }


ENTRIES = [{"name": "a", "path": "cat/a.csv"}]


def test_data_version_is_deterministic(tmp_path):
    cfg = fake_cfg(tmp_path)
    first = versioning.build_data_manifest(cfg, ENTRIES)
    second = versioning.build_data_manifest(cfg, ENTRIES)
    assert first["data_version"] == second["data_version"]
    assert first["data_version"].startswith("data-")
    assert first["files"][0]["rows"] == 2
    assert first["rows_total"] == 2


def test_data_version_changes_with_file_labels_or_split(tmp_path):
    cfg = fake_cfg(tmp_path)
    base = versioning.build_data_manifest(cfg, ENTRIES)["data_version"]

    (tmp_path / "NAB" / "data" / "cat" / "a.csv").write_text("timestamp,value\n2020-01-01,9\n")
    changed_file = versioning.build_data_manifest(cfg, ENTRIES)["data_version"]
    assert changed_file != base

    (tmp_path / "NAB" / "labels" / "combined_windows.json").write_text('{"a": []}')
    changed_labels = versioning.build_data_manifest(cfg, ENTRIES)["data_version"]
    assert changed_labels != changed_file

    cfg["split"] = {"train": 0.4, "validation": 0.2, "test": 0.4}
    assert versioning.build_data_manifest(cfg, ENTRIES)["data_version"] != changed_labels


def test_model_version_depends_on_data_config_and_code(tmp_path):
    cfg = fake_cfg(tmp_path)
    base = versioning.model_version_id("data-1", cfg, code="code-1")
    assert base == versioning.model_version_id("data-1", cfg, code="code-1")
    assert base.startswith("model-")
    assert versioning.model_version_id("data-2", cfg, code="code-1") != base
    assert versioning.model_version_id("data-1", cfg, code="code-2") != base
    cfg["detection"]["warning_evidence"] = 6.0
    assert versioning.model_version_id("data-1", cfg, code="code-1") != base


def test_code_version_is_stable():
    assert versioning.code_version() == versioning.code_version()
    assert versioning.code_version().startswith("code-")


def _archive(cfg, tmp_path, version, payload):
    src = tmp_path / "a.pkl"
    src.write_bytes(payload)
    info = versioning.archive_detector(cfg, version, src)
    versioning.write_manifest(cfg, version, {"series": {"a": info}})
    return info


def test_activate_copies_archived_detectors(tmp_path):
    cfg = fake_cfg(tmp_path)
    _archive(cfg, tmp_path, "model-old", b"old")
    _archive(cfg, tmp_path, "model-new", b"new")

    assert versioning.activate_files(cfg, "model-new") == ["a"]
    assert (versioning.active_dir(cfg) / "a.pkl").read_bytes() == b"new"

    versioning.activate_files(cfg, "model-old")
    assert (versioning.active_dir(cfg) / "a.pkl").read_bytes() == b"old"
    assert not list(versioning.active_dir(cfg).glob(".*.tmp"))


def test_activate_refuses_tampered_artifact(tmp_path):
    cfg = fake_cfg(tmp_path)
    _archive(cfg, tmp_path, "model-x", b"good")
    (versioning.version_dir(cfg, "model-x") / "a.pkl").write_bytes(b"evil")
    with pytest.raises(ValueError, match="повреждён"):
        versioning.activate_files(cfg, "model-x")
    assert not (versioning.active_dir(cfg) / "a.pkl").exists()


@pytest.mark.parametrize("bad", ["", "../etc", "a/b", ".hidden"])
def test_version_dir_rejects_path_tricks(tmp_path, bad):
    with pytest.raises(ValueError):
        versioning.version_dir(fake_cfg(tmp_path), bad)


def test_manifest_round_trip(tmp_path):
    cfg = fake_cfg(tmp_path)
    versioning.write_manifest(cfg, "model-y", {"model_version": "model-y", "x": 1})
    assert versioning.read_manifest(cfg, "model-y")["x"] == 1
    raw = (versioning.version_dir(cfg, "model-y") / "manifest.json").read_text()
    assert json.loads(raw)["model_version"] == "model-y"
