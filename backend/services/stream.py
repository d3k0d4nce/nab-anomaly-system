"""Streaming replay worker.

NAB has no live feed, so the worker replays each series' test segment as a
stream: one point per series every `interval_seconds`. Timestamps are moved
forward by whole weeks past the data already stored, which keeps the time of
day and day of week and never collides with existing observations. When a
segment ends, the next loop starts with a fresh warm-up.

The replay position is stored in `stream_state`, so a restarted worker
continues where it stopped; a point that was already processed is skipped by
the service's duplicate check.
"""
from __future__ import annotations

import logging
import os
import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from ..core.db import connect
from ..infrastructure import repository as repo
from . import monitoring
from .replay import ReplayService, Runtime

WEEK_SECONDS = 7 * 86400
PRE_TEST_SPLITS = ("train", "validation")


def replay_shift(test_start: pd.Timestamp, latest_ts: Optional[pd.Timestamp], step_seconds: int) -> int:
    """Smallest whole number of weeks that moves the segment past stored data."""
    if latest_ts is None or latest_ts < test_start:
        weeks = 1
    else:
        weeks = int((latest_ts - test_start).total_seconds() // WEEK_SECONDS) + 1
    shift = weeks * WEEK_SECONDS
    if shift % step_seconds:
        shift += step_seconds - shift % step_seconds
    return shift


def stream_settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    section = cfg.get("stream") or {}
    env_series = os.getenv("NAB_STREAM_SERIES", "").strip()
    if env_series:
        series = [s.strip() for s in env_series.split(",") if s.strip()]
    else:
        series = list(section.get("series") or [e["name"] for e in cfg.get("benchmark", [])])
    return {
        "series": series,
        "interval_seconds": float(os.getenv("NAB_STREAM_INTERVAL") or section.get("interval_seconds", 1.0)),
        "drop_probability": float(os.getenv("NAB_STREAM_DROP_PROB") or section.get("drop_probability", 0.0)),
        "heartbeat_file": os.getenv("NAB_STREAM_HEARTBEAT") or section.get(
            "heartbeat_file", "/tmp/nab_stream_heartbeat"
        ),
    }


def heartbeat_age(path: str) -> Optional[float]:
    try:
        return time.time() - Path(path).stat().st_mtime
    except OSError:
        return None


@dataclass
class StreamSeries:
    name: str
    series_id: int
    step: int
    test: List[Tuple[pd.Timestamp, float]]
    loop_no: int = 0
    cursor: int = 0
    shift: int = 0
    emitted: int = 0
    dropped: int = 0
    runtime: Optional[Runtime] = None
    e2e_ms: Deque[float] = field(default_factory=lambda: deque(maxlen=500))

    @property
    def e2e_p95(self) -> Optional[float]:
        return float(np.percentile(list(self.e2e_ms), 95)) if self.e2e_ms else None


class StreamWorker:
    def __init__(
        self,
        service: ReplayService,
        series: Sequence[str],
        interval_seconds: float = 1.0,
        drop_probability: float = 0.0,
        heartbeat_file: Optional[str] = None,
        seed: int = 42,
        logger: Optional[logging.Logger] = None,
    ):
        if not 0.0 <= drop_probability < 1.0:
            raise ValueError("drop_probability must be in [0, 1)")
        self.service = service
        self.cfg = service.cfg
        self.series_names = list(series)
        self.interval = max(0.05, float(interval_seconds))
        self.drop_probability = float(drop_probability)
        self.heartbeat_file = heartbeat_file
        self.rng = random.Random(seed)
        self.logger = logger or logging.getLogger("nab_stream")
        self.monitoring = monitoring.settings(self.cfg)
        self.items: List[StreamSeries] = []
        self.active_version: Optional[str] = None
        self.previous_statuses: Dict[str, Dict[str, str]] = {}
        self._last_snapshot = 0.0
        self._last_prune = 0.0

    # --- lifecycle -----------------------------------------------------------

    def setup(self) -> None:
        with connect(self.cfg) as conn:
            self.active_version = repo.fetch_active_model_version(conn)
            self.previous_statuses = repo.fetch_last_snapshot_statuses(conn)
            for name in self.series_names:
                meta = repo.fetch_series_meta(conn, name)
                if meta is None:
                    self.logger.warning("stream: unknown series %s, skipped", name)
                    continue
                test = repo.fetch_series_points(conn, meta["series_id"], ["test"])
                if len(test) < 2:
                    self.logger.warning("stream: %s has no test segment, skipped", name)
                    continue
                state = repo.ensure_stream_state(conn, name)
                item = StreamSeries(
                    name=name,
                    series_id=meta["series_id"],
                    step=int(meta["step_seconds"]),
                    test=test,
                    loop_no=int(state["loop_no"]),
                    cursor=int(state["cursor"]),
                    shift=int(state["shift_seconds"]),
                    emitted=int(state["emitted"]),
                    dropped=int(state["dropped"]),
                )
                if item.shift == 0 or item.cursor >= len(item.test):
                    self._start_loop(conn, item)
                self.items.append(item)
            repo.insert_log(
                conn, None, None, "STREAM",
                f"поток запущен: {len(self.items)} рядов, интервал {self.interval:g} с, "
                f"потеря точек {self.drop_probability:.0%}, модель {self.active_version or 'без реестра'}",
            )
        if not self.items:
            raise RuntimeError("stream: no series to replay; run the pipeline first")
        for item in self.items:
            self._warm(item)
        self.logger.info("stream ready: %s", ", ".join(i.name for i in self.items))

    def run(self, max_ticks: Optional[int] = None, stop: Optional[threading.Event] = None) -> None:
        stop = stop or threading.Event()
        self.setup()
        ticks = 0
        try:
            while not stop.is_set():
                started = time.monotonic()
                try:
                    self.tick()
                except Exception:  # keep streaming through transient DB errors
                    self.logger.exception("stream tick failed")
                    stop.wait(min(5.0, self.interval * 5))
                ticks += 1
                if max_ticks is not None and ticks >= max_ticks:
                    break
                stop.wait(max(0.0, self.interval - (time.monotonic() - started)))
        finally:
            with connect(self.cfg) as conn:
                self._save_states(conn)
                repo.insert_log(conn, None, None, "STREAM", "поток остановлен")
            self.logger.info("stream stopped after %d ticks", ticks)

    # --- one step ------------------------------------------------------------

    def tick(self) -> List[Dict[str, Any]]:
        with connect(self.cfg) as conn:
            states = repo.fetch_stream_states(conn)
            active = repo.fetch_active_model_version(conn)
        if active != self.active_version:
            self._reload(active)
        results = []
        for item in self.items:
            if states.get(item.name, {}).get("paused"):
                continue
            result = self._emit(item)
            if result is not None:
                results.append(result)
        with connect(self.cfg) as conn:
            self._save_states(conn)
            self._maybe_snapshot(conn)
        self._touch_heartbeat()
        return results

    def _emit(self, item: StreamSeries) -> Optional[Dict[str, Any]]:
        if item.cursor >= len(item.test):
            with connect(self.cfg) as conn:
                self._start_loop(conn, item)
            self._warm(item)
        ts, value = item.test[item.cursor]
        item.cursor += 1
        if self.drop_probability and self.rng.random() < self.drop_probability:
            item.dropped += 1
            return None
        started = time.perf_counter()
        try:
            result = self.service.process_point(
                item.name,
                ts + pd.Timedelta(seconds=item.shift),
                value,
                persist=True,
                runtime=item.runtime,
                split="live",
            )
        except ValueError as exc:
            if "уже обработано" in str(exc):
                return None  # replayed after a restart: already in the database
            raise
        item.e2e_ms.append((time.perf_counter() - started) * 1000.0)
        item.emitted += 1
        return result

    # --- helpers -------------------------------------------------------------

    def _start_loop(self, conn, item: StreamSeries) -> None:
        latest = repo.fetch_latest_observation_ts(conn, item.series_id)
        item.shift = replay_shift(item.test[0][0], latest, item.step)
        item.cursor = 0
        item.loop_no += 1
        start = item.test[0][0] + pd.Timedelta(seconds=item.shift)
        repo.insert_log(
            conn, None, None, "STREAM",
            f"{item.name}: цикл {item.loop_no}, {len(item.test)} точек с {start:%Y-%m-%d %H:%M}",
        )

    def _warm(self, item: StreamSeries) -> None:
        runtime = self.service.build_runtime(item.name)
        with connect(self.cfg) as conn:
            pre = repo.fetch_series_points(
                conn,
                item.series_id,
                PRE_TEST_SPLITS,
                limit=self.service.history_limit(runtime),
                newest=True,
            )
        shift = pd.Timedelta(seconds=item.shift)
        runtime.warmup([(ts + shift, v) for ts, v in pre + item.test[: item.cursor]])
        item.runtime = runtime

    def _reload(self, active: Optional[str]) -> None:
        self.logger.info("stream: active model %s -> %s, reloading", self.active_version, active)
        for item in self.items:
            self._warm(item)
        self.active_version = active
        with connect(self.cfg) as conn:
            repo.insert_log(conn, None, None, "STREAM", f"поток переключён на {active}")

    def _save_states(self, conn) -> None:
        for item in self.items:
            repo.update_stream_state(
                conn,
                item.name,
                loop_no=item.loop_no,
                cursor=item.cursor,
                shift_seconds=item.shift,
                emitted=item.emitted,
                dropped=item.dropped,
                model_version=item.runtime.model_version if item.runtime else None,
                e2e_p95_ms=item.e2e_p95,
            )

    def _maybe_snapshot(self, conn) -> None:
        now = time.monotonic()
        if now - self._last_snapshot < float(self.monitoring["snapshot_seconds"]):
            return
        self._last_snapshot = now
        overview = monitoring.collect(conn, self.cfg)
        self.previous_statuses = monitoring.record_snapshot(conn, overview, self.previous_statuses)
        if now - self._last_prune > 3600:
            self._last_prune = now
            repo.prune_snapshots(conn, int(self.monitoring["snapshot_keep_hours"]))

    def _touch_heartbeat(self) -> None:
        if not self.heartbeat_file:
            return
        try:
            Path(self.heartbeat_file).write_text(str(time.time()), encoding="utf-8")
        except OSError:
            self.logger.warning("stream: cannot write heartbeat %s", self.heartbeat_file)
