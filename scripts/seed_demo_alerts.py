#!/usr/bin/env python
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))

from nab_system.core.config import load_config
from nab_system.core.db import connect
from nab_system.infrastructure.repository import normalize_ts


@dataclass(frozen=True)
class DemoAlert:
    series: str
    timestamp: str
    alert_type: str
    deviation_kind: str
    response_limit_min: int
    evidence: float


DEMO_ALERTS = (
    DemoAlert(
        series="nyc_taxi",
        timestamp="2015-01-27 08:00:00+00",
        alert_type="INCIDENT",
        deviation_kind="seasonal",
        response_limit_min=2,
        evidence=7.46,
    ),
    DemoAlert(
        series="nyc_taxi",
        timestamp="2015-01-25 08:30:00+00",
        alert_type="WARNING",
        deviation_kind="level_shift",
        response_limit_min=5,
        evidence=5.63,
    ),
    DemoAlert(
        series="ec2_request_latency_system_failure",
        timestamp="2014-03-21 03:41:00+00",
        alert_type="INCIDENT",
        deviation_kind="spike",
        response_limit_min=2,
        evidence=10.91,
    ),
)


def _operator_id(conn, login: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT engineer_id FROM duty_engineers "
            "WHERE login = %s AND is_active = TRUE",
            (login,),
        )
        row = cur.fetchone()
    if row is None:
        raise SystemExit(f"Активный оператор с логином {login!r} не найден")
    return int(row[0])


def _seed_alert(conn, engineer_id: int, demo: DemoAlert) -> str:
    ts = normalize_ts(pd.Timestamp(demo.timestamp)).to_pydatetime()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT o.observation_id, o.value, d.decision_id, a.alert_id
            FROM observations o
            JOIN time_series t ON t.series_id = o.series_id
            JOIN decisions d ON d.observation_id = o.observation_id
            LEFT JOIN alerts a ON a.decision_id = d.decision_id
            WHERE t.name = %s AND o.ts = %s
            """,
            (demo.series, ts),
        )
        row = cur.fetchone()
        if row is None:
            return f"пропуск: {demo.series} @ {ts} — нет наблюдения или решения"
        observation_id, value, decision_id, alert_id = row

        cur.execute(
            """
            UPDATE decisions
            SET action = %s,
                evidence = %s,
                anomaly_score = %s,
                reason = %s
            WHERE decision_id = %s
            """,
            (
                demo.alert_type,
                float(demo.evidence),
                float(demo.evidence),
                "DEMO: подготовлено для показа возможностей оператора",
                int(decision_id),
            ),
        )

        cur.execute(
            """
            INSERT INTO alerts(
                decision_id, engineer_id, alert_type, status,
                deviation_kind, response_limit_min, created_at
            ) VALUES (%s, %s, %s, 'OPEN', %s, %s, now())
            ON CONFLICT (decision_id) DO UPDATE
              SET engineer_id = EXCLUDED.engineer_id,
                  alert_type = EXCLUDED.alert_type,
                  status = 'OPEN',
                  deviation_kind = EXCLUDED.deviation_kind,
                  response_limit_min = EXCLUDED.response_limit_min,
                  created_at = now()
            RETURNING alert_id
            """,
            (
                int(decision_id),
                int(engineer_id),
                demo.alert_type,
                demo.deviation_kind,
                int(demo.response_limit_min),
            ),
        )
        alert_id = int(cur.fetchone()[0])

        cur.execute("DELETE FROM check_results WHERE alert_id = %s", (alert_id,))
        cur.execute("DELETE FROM log_entries WHERE alert_id = %s", (alert_id,))
        cur.execute(
            """
            INSERT INTO log_entries(observation_id, alert_id, entry_type, message)
            VALUES (%s, %s, 'ALERT', %s)
            """,
            (
                int(observation_id),
                alert_id,
                f"DEMO {demo.alert_type} ({demo.deviation_kind}), "
                f"evidence={demo.evidence:.2f}, value={float(value):.2f}",
            ),
        )
        return (
            f"OK: alert_id={alert_id}, {demo.alert_type}, {demo.series}, "
            f"{ts}, value={float(value):.2f}"
        )


def main() -> None:
    cfg = load_config()
    login = os.getenv("NAB_DEMO_OPERATOR_LOGIN", "operator")
    with connect(cfg) as conn:
        engineer_id = _operator_id(conn, login)
        for demo in DEMO_ALERTS:
            print(_seed_alert(conn, engineer_id, demo))
    print("Демо-алерты готовы: 3 OPEN-записи назначены оператору.")


if __name__ == "__main__":
    main()
