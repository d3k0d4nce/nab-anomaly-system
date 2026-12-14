from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from ..analytics.actions import INCIDENT, SKIP, WARNING, ActionEngine, DecisionRecord
from ..analytics.detector import AnomalyDetector
from ..analytics.features import OnlineFeatureState, fill_missing_steps
from ..core import security as auth
from ..core.config import load_config
from ..core.db import apply_schema, connect
from ..infrastructure import repository as repo


@dataclass
class Runtime:
    name: str
    series_id: int
    step_seconds: int
    criticality: int
    detector: AnomalyDetector
    params_id: int
    online: OnlineFeatureState
    action: ActionEngine
    engineer_ids: List[int] = field(default_factory=list)
    model_version: str = "v1"
    artifact_signature: tuple = ()
    episode_ids: Dict[str, int] = field(default_factory=dict)
    episode_incident: Dict[str, bool] = field(default_factory=dict)
    last_episode_key: Optional[str] = None

    def warmup(self, observations: List[tuple[pd.Timestamp, float]], actions: bool = True) -> None:
        for ts, value in observations:
            features = self.online.update(pd.Timestamp(ts), float(value))
            if actions:
                evidence, probability = self.detector.score_features(features)
                self.action.process(pd.Timestamp(ts), evidence, probability, features)


def artifact_signature(path: Path) -> tuple:
    """Changes when a model activation replaces the detector file."""
    try:
        st = path.stat()
    except OSError:
        return ()
    return (st.st_ino, st.st_mtime_ns, st.st_size)


class ReplayService:
    """Streaming replay service shared by the demo CLI and the FastAPI app."""

    def __init__(
        self,
        cfg_path: Optional[str] = None,
        logger: Optional[logging.Logger] = None,
        bootstrap: bool = True,
    ):
        self.cfg = load_config(cfg_path)
        self.logger = logger or logging.getLogger("nab_service")
        self.runtimes: Dict[str, Runtime] = {}
        if bootstrap:
            apply_schema(self.cfg)
            with connect(self.cfg) as conn:
                ids = auth.seed_default_users(conn)
            self.engineer_ids = list(ids.values())[:1]
        else:
            # Secondary processes (the stream worker) must not re-run schema
            # migrations or reset users: the API owns that on startup.
            with connect(self.cfg) as conn:
                self.engineer_ids = repo.fetch_default_engineer_ids(conn)

    def detector_path(self, name: str) -> Path:
        return Path(self.cfg["paths"]["artifacts"]) / "detectors" / f"{name}.pkl"

    def build_runtime(self, name: str) -> Runtime:
        """Load the active detector for a series into a fresh, empty runtime."""
        detector_path = self.detector_path(name)
        if not detector_path.exists():
            raise FileNotFoundError(f"Detector not found: {detector_path}. Run the pipeline first.")
        signature = artifact_signature(detector_path)
        detector = AnomalyDetector.load(str(detector_path))
        with connect(self.cfg) as conn:
            meta = repo.fetch_series_meta(conn, name)
            if meta is None:
                raise ValueError(f"Unknown series: {name}")
            params_id = repo.insert_detection_params(conn, meta["series_id"], detector.params.as_db_dict())
        return Runtime(
            name=name,
            series_id=meta["series_id"],
            step_seconds=meta["step_seconds"],
            criticality=meta["criticality"],
            detector=detector,
            params_id=params_id,
            online=OnlineFeatureState(detector.ctx, keep=detector.params.min_history),
            action=ActionEngine(
                detector.params,
                response_warning_min=int(self.cfg["actions"]["response_warning_min"]),
                response_incident_min=int(self.cfg["actions"]["response_incident_min"]),
            ),
            engineer_ids=list(self.engineer_ids),
            model_version=str(detector.params.version),
            artifact_signature=signature,
        )

    def history_limit(self, runtime: Runtime) -> int:
        return max(int(runtime.detector.params.min_history), 2 * int(runtime.detector.ctx.period))

    def load_runtime(self, name: str, before_ts: Optional[pd.Timestamp] = None) -> Runtime:
        cached = self.runtimes.get(name)
        # Another process (CLI rollback, a retrain) may have activated a
        # different model version since this runtime was built.
        if cached is not None and cached.artifact_signature == artifact_signature(self.detector_path(name)):
            return cached
        runtime = self.build_runtime(name)
        if before_ts is not None:
            with connect(self.cfg) as conn:
                history = repo.fetch_recent_observations(
                    conn, runtime.series_id, before_ts, limit=self.history_limit(runtime)
                )
            runtime.warmup(history)
        self.runtimes[name] = runtime
        return runtime

    def _persist(self, runtime: Runtime, rec: DecisionRecord, oid: int, episode_id: Optional[int]) -> Optional[int]:
        with connect(self.cfg) as conn:
            dec_map = repo.insert_decisions_bulk(
                conn,
                [
                    (
                        oid,
                        runtime.params_id,
                        episode_id,
                        rec.probability,
                        rec.evidence,
                        rec.action,
                        rec.reason,
                        rec.latency_ms,
                    )
                ],
            )
            decision_id = dec_map.get(oid)
            if decision_id is None:
                return None
            if rec.action not in (WARNING, INCIDENT):
                repo.insert_log(
                    conn,
                    oid,
                    None,
                    "DECISION",
                    f"{rec.action} ({rec.kind}), evidence={rec.evidence:.2f}, p={rec.probability:.3f}",
                )
                return None
            engineer = runtime.engineer_ids[0] if runtime.engineer_ids else None
            limit = (
                int(self.cfg["actions"]["response_warning_min"])
                if rec.action == WARNING
                else int(self.cfg["actions"]["response_incident_min"])
            )
            alert_id = repo.insert_alert(
                conn, decision_id, engineer, rec.action, rec.kind, limit
            )
            repo.insert_log(
                conn,
                oid,
                alert_id,
                "ALERT",
                f"{rec.action} ({rec.kind}), evidence={rec.evidence:.2f}, p={rec.probability:.3f}",
            )
            return alert_id

    def process_point(
        self,
        name: str,
        ts: pd.Timestamp,
        value: float,
        persist: bool = True,
        runtime: Optional[Runtime] = None,
        allow_existing: bool = False,
        split: str = "live",
    ) -> Dict[str, Any]:
        ts = pd.Timestamp(ts)
        if pd.isna(ts):
            raise ValueError("Некорректная метка времени наблюдения")
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Некорректное значение наблюдения") from exc
        if not math.isfinite(value):
            raise ValueError("Значение наблюдения должно быть конечным числом")

        if persist and not allow_existing:
            with connect(self.cfg) as conn:
                series_id = repo.fetch_series_id(conn, name)
                if series_id is None:
                    raise ValueError(f"Unknown series: {name}")
                existing_oid = repo.fetch_observation_id(conn, series_id, ts)
                if existing_oid is not None:
                    existing = repo.fetch_decision_for_observation(conn, existing_oid)
                    if existing is not None:
                        raise ValueError("Наблюдение с такой меткой времени уже обработано")

        rt = runtime or self.load_runtime(name, before_ts=ts)
        last_seen = getattr(rt.online, "timestamps", None)
        if runtime is None and last_seen and ts <= last_seen[-1]:
            # The cached API runtime is ahead of this point: rebuild its
            # history up to `ts` instead of scoring out of order.
            self.runtimes.pop(name, None)
            rt = self.load_runtime(name, before_ts=ts)
        gap = fill_missing_steps(rt.online, ts, value, int(getattr(rt, "step_seconds", 0) or 1))
        history_count = len(rt.online.values)
        min_history = int(rt.detector.params.min_history)
        enough_history = history_count >= min_history
        t0 = time.perf_counter()
        features = rt.online.update(ts, value)
        if enough_history:
            evidence, probability = rt.detector.score_features(features)
            rec = rt.action.process(ts, evidence, probability, features)
        else:
            evidence = 0.0
            probability = 0.0
            rec = DecisionRecord(
                ts=ts,
                action=SKIP,
                reason=(
                    "недостаточно наблюдений для оценки "
                    f"({history_count}/{min_history})"
                ),
                evidence=0.0,
                probability=0.0,
                kind="insufficient_history",
            )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        rec.latency_ms = max(1, int(round(elapsed_ms)))

        episode_id = None
        if rec.episode_key:
            rt.last_episode_key = rec.episode_key
            episode = (
                rt.action.active
                if rt.action.active is not None and rt.action.active.key == rec.episode_key
                else None
            )
            warning_sent = bool(episode.warning_sent) if episode else rec.action == WARNING
            incident = bool(rt.episode_incident.get(rec.episode_key, False)) or rec.action == INCIDENT
            rt.episode_incident[rec.episode_key] = incident
            with connect(self.cfg) as conn:
                ids = repo.insert_episodes(
                    conn,
                    rt.series_id,
                    [
                        {
                            "started_at": pd.Timestamp(rec.episode_key).to_pydatetime(),
                            "ended_at": pd.Timestamp(ts).to_pydatetime()
                            if rec.action == INCIDENT
                            else None,
                            "peak_evidence": rec.evidence,
                            "warning_sent": warning_sent,
                            "incident_sent": incident,
                            "final_action": INCIDENT if incident else WARNING,
                        }
                    ],
                )
                episode_id = ids[0]
                rt.episode_ids[rec.episode_key] = episode_id
        elif rec.reason.startswith("эпизод завершён") and rt.last_episode_key:
            episode = rt.action.episodes.get(rt.last_episode_key)
            incident = bool(rt.episode_incident.get(rt.last_episode_key, False))
            warning_sent = bool(episode.warning_sent) if episode else True
            with connect(self.cfg) as conn:
                ids = repo.insert_episodes(
                    conn,
                    rt.series_id,
                    [
                        {
                            "started_at": pd.Timestamp(rt.last_episode_key).to_pydatetime(),
                            "ended_at": pd.Timestamp(ts).to_pydatetime(),
                            "peak_evidence": rec.evidence,
                            "warning_sent": warning_sent,
                            "incident_sent": incident,
                            "final_action": INCIDENT if incident else WARNING,
                        }
                    ],
                )
                episode_id = ids[0]

        alert_id = None
        if persist:
            with connect(self.cfg) as conn:
                oid = repo.fetch_observation_id(conn, rt.series_id, ts)
                if oid is None:
                    oid = repo.insert_observation(conn, rt.series_id, ts, value, split=split)
            alert_id = self._persist(rt, rec, oid, episode_id)

        return {
            "series": name,
            "timestamp": pd.Timestamp(ts).isoformat(),
            "value": float(value),
            "evidence": float(evidence),
            "probability": float(probability),
            "action": rec.action,
            "reason": rec.reason,
            "kind": rec.kind,
            "episode_key": rec.episode_key,
            "alert_id": alert_id,
            "latency_ms": rec.latency_ms,
            "model_version": getattr(rt, "model_version", None),
            "features": features,
            "data_quality": {
                "value_finite": True,
                "timestamp_valid": True,
                "history_count": history_count,
                "min_history": min_history,
                "enough_history": enough_history,
                **gap,
            },
        }

    def demo(self, write_log: bool = True) -> Dict[str, Any]:
        name = self.cfg["demo"]["series"]
        runtime = self.load_runtime(name)
        with connect(self.cfg) as conn:
            windows = repo.fetch_test_windows(conn, runtime.series_id)
            if not windows:
                raise RuntimeError(f"No test label windows for {name}")
            window = windows[0]
            onset = repo.normalize_ts(window["onset_ts"] or window["start_ts"])
            start_ts = repo.normalize_ts(window["start_ts"])
            end_ts = repo.normalize_ts(window["end_ts"])
            radius_cfg = int(self.cfg["demo"].get("window_radius", 36))
            radius_obs = radius_cfg if radius_cfg <= 200 else max(6, int(radius_cfg / runtime.step_seconds))
            demo_start = onset - pd.Timedelta(seconds=runtime.step_seconds * radius_obs)
            demo_end = onset + pd.Timedelta(seconds=runtime.step_seconds * radius_obs)
            if demo_start < start_ts:
                demo_start = start_ts - pd.Timedelta(seconds=runtime.step_seconds * 6)
            if demo_end > end_ts:
                demo_end = end_ts
            history = repo.fetch_recent_observations(
                conn,
                runtime.series_id,
                demo_start,
                limit=max(runtime.detector.params.min_history, 2 * runtime.detector.ctx.period),
            )
            frame = repo.fetch_observations_between(conn, runtime.series_id, demo_start, demo_end)
        runtime.warmup(history)
        rows: List[Dict[str, Any]] = []
        for ts, row in frame.iterrows():
            rows.append(
                self.process_point(
                    name,
                    ts,
                    float(row["value"]),
                    persist=True,
                    runtime=runtime,
                    allow_existing=True,
                )
            )

        failure_start = next(
            (pd.Timestamp(r["timestamp"]) for r in rows if r["action"] in (WARNING, INCIDENT)),
            onset,
        )
        recovery_start = next(
            (
                pd.Timestamp(r["timestamp"])
                for r in rows
                if pd.Timestamp(r["timestamp"]) > failure_start
                and r["reason"].startswith("эпизод завершён")
            ),
            None,
        )
        lines = [
            f"DEMO {name}",
            f"window: {start_ts} .. {end_ts}",
            f"onset:  {onset}",
            f"replay: {demo_start} .. {demo_end}",
            f"failure start: {failure_start}",
            f"recovery start: {recovery_start}",
            "",
            f"{'timestamp':<20} {'value':>10} {'evidence':>9} {'p':>6}  {'action':<9} phase",
        ]
        for r in rows:
            ts = pd.Timestamp(r["timestamp"])
            if ts < failure_start:
                phase = "normal"
            elif recovery_start is None or ts < recovery_start:
                phase = "failure"
            else:
                phase = "recovery"
            lines.append(
                f"{ts.strftime('%Y-%m-%d %H:%M'):<20} {r['value']:>10.2f} "
                f"{r['evidence']:>9.2f} {r['probability']:>6.3f}  {r['action']:<9} {phase}"
            )
        counts = pd.Series([r["action"] for r in rows]).value_counts().to_dict()
        lines += ["", f"actions: {counts}"]
        text = "\n".join(lines)
        if write_log:
            path = Path(self.cfg["paths"]["reports"]) / "demo_log.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        print(text)
        return {"rows": rows, "counts": counts, "window": window, "onset": onset}


    def create_operator(
        self,
        full_name: str,
        login: str,
        password: str,
        contact: str = "",
    ) -> Dict[str, Any]:
        with connect(self.cfg) as conn:
            return auth.create_operator(conn, full_name, login, password, contact)
