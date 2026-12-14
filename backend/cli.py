from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
from pathlib import Path

from .analytics.audit import run_audit
from .core.config import load_config
from .core.db import apply_schema, connect, reset_schema
from .analytics.pipeline import run_pipeline
from .analytics.reports import generate_reports
from .analytics.sandbox import SCENARIO_ORDER, run_stage5
from .core import versioning
from .infrastructure import repository as repo
from .infrastructure.repository import fetch_alerts, fetch_quality_stats
from .services import monitoring
from .services.replay import ReplayService
from .services.stream import StreamWorker, heartbeat_age, stream_settings


def cmd_init_db(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    if args.reset:
        reset_schema(cfg)
        print("Database reset and schema applied.")
    else:
        apply_schema(cfg)
        print("Schema applied.")


def cmd_audit(args: argparse.Namespace) -> None:
    rows = run_audit(args.config)
    print(json.dumps(rows, ensure_ascii=False, indent=2))


def cmd_pipeline(args: argparse.Namespace) -> None:
    only = args.only.split(",") if args.only else None
    metrics = run_pipeline(
        cfg_path=args.config,
        reset_db=not args.no_reset,
        only=only,
        include_stress=not args.no_stress,
    )
    print(json.dumps(metrics["pilot_aggregate_combined"], ensure_ascii=False, indent=2))


def cmd_demo(args: argparse.Namespace) -> None:
    service = ReplayService(args.config)
    service.demo(write_log=True)


def cmd_report(args: argparse.Namespace) -> None:
    path = generate_reports(args.config)
    print(f"Report written to {path}")


def cmd_sandbox(args: argparse.Namespace) -> None:
    scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()] if args.scenarios else None
    if scenarios:
        unknown = sorted(set(scenarios) - set(SCENARIO_ORDER))
        if unknown:
            sys.exit(f"unknown scenarios: {', '.join(unknown)}; known: {', '.join(SCENARIO_ORDER)}")
    payload = run_stage5(
        cfg_path=args.config,
        series_name=args.series,
        scenarios=scenarios,
        use_synthetic=args.synthetic,
    )
    print(json.dumps(payload["aggregate"], ensure_ascii=False, indent=2))
    print(f"Report written to {payload['report_md']}")


def cmd_alerts(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    with connect(cfg) as conn:
        print(json.dumps(fetch_alerts(conn, limit=args.limit), ensure_ascii=False, indent=2, default=str))


def cmd_stats(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    with connect(cfg) as conn:
        print(json.dumps(fetch_quality_stats(conn, limit=args.limit), ensure_ascii=False, indent=2, default=str))


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .api.app import create_app

    app = create_app(args.config)
    uvicorn.run(app, host=args.host, port=args.port)


def cmd_stream(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    service = ReplayService(args.config, bootstrap=False)
    settings = stream_settings(service.cfg)
    if args.series:
        settings["series"] = [s.strip() for s in args.series.split(",") if s.strip()]
    if args.interval is not None:
        settings["interval_seconds"] = args.interval
    if args.drop_prob is not None:
        settings["drop_probability"] = args.drop_prob
    worker = StreamWorker(
        service,
        settings["series"],
        interval_seconds=settings["interval_seconds"],
        drop_probability=settings["drop_probability"],
        heartbeat_file=settings["heartbeat_file"],
    )
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    worker.run(max_ticks=args.max_ticks, stop=stop)


def cmd_stream_health(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    age = heartbeat_age(stream_settings(cfg)["heartbeat_file"])
    if age is None or age > args.max_age:
        print(f"stream unhealthy: heartbeat age {age}")
        sys.exit(1)
    print(f"stream ok: heartbeat {age:.1f}s ago")


def cmd_models_list(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    with connect(cfg) as conn:
        rows = repo.fetch_model_versions(conn, limit=args.limit)
    for row in rows:
        pilot = (row.get("metrics") or {}).get("pilot") or {}
        mark = "*" if row["status"] == "active" else " "
        print(
            f"{mark} {row['model_version']}  {row['data_version']}  {row['code_version']}  "
            f"{row['trained_at']:%Y-%m-%d %H:%M}  F1={pilot.get('f1', float('nan')):.3f}  {row['status']}"
        )


def cmd_models_activate(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    with connect(cfg) as conn:
        known = {r["model_version"] for r in repo.fetch_model_versions(conn, limit=1000)}
        previous = repo.fetch_active_model_version(conn)
    if args.version not in known:
        sys.exit(f"unknown model version: {args.version}")
    activated = versioning.activate_files(cfg, args.version)
    with connect(cfg) as conn:
        repo.set_active_model(conn, args.version)
        repo.insert_log(conn, None, None, "MODEL", f"CLI: активирована {args.version} (было {previous or '—'})")
    print(f"active: {args.version} (was {previous}); detectors: {', '.join(activated)}")
    print("the stream worker and the API reload the new detectors automatically")


def cmd_monitor(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    with connect(cfg) as conn:
        overview = monitoring.collect(conn, cfg)
    if args.prometheus:
        print(monitoring.render_prometheus(overview), end="")
    else:
        print(json.dumps(overview, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nab-anomaly", description="NAB anomaly detection system")
    parser.add_argument("--config", default=None, help="path to config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init-db", help="create the PostgreSQL schema")
    p.add_argument("--reset", action="store_true", help="drop existing tables first")
    p.set_defaults(func=cmd_init_db)

    p = sub.add_parser("audit", help="audit NAB series and write data_audit reports")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("pipeline", help="run audit, training, evaluation and persistence")
    p.add_argument("--no-reset", action="store_true", help="keep existing database rows")
    p.add_argument("--only", default=None, help="comma-separated series names")
    p.add_argument("--no-stress", action="store_true", help="skip stress series")
    p.set_defaults(func=cmd_pipeline)

    p = sub.add_parser("demo", help="replay a normal -> failure -> recovery window")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("report", help="build figures and final_report.md")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("sandbox", help="stage 5: fault-injection sandbox, operator load and error cost")
    p.add_argument("--series", default=None, help="base series name (default: sandbox.base_series)")
    p.add_argument(
        "--scenarios",
        default=None,
        help=f"comma-separated subset of: {', '.join(SCENARIO_ORDER)}",
    )
    p.add_argument("--synthetic", action="store_true", help="use a synthetic series instead of NAB")
    p.set_defaults(func=cmd_sandbox)

    p = sub.add_parser("alerts", help="show recent alerts")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_alerts)

    p = sub.add_parser("stats", help="show quality statistics")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("stream", help="replay test segments as a live stream")
    p.add_argument("--series", default=None, help="comma-separated series (default: config stream.series)")
    p.add_argument("--interval", type=float, default=None, help="seconds between ticks")
    p.add_argument("--drop-prob", type=float, default=None, help="share of points to drop (fault injection)")
    p.add_argument("--max-ticks", type=int, default=None, help="stop after N ticks")
    p.set_defaults(func=cmd_stream)

    p = sub.add_parser("stream-health", help="exit 1 if the stream heartbeat is stale")
    p.add_argument("--max-age", type=float, default=60.0)
    p.set_defaults(func=cmd_stream_health)

    p = sub.add_parser("models", help="model version registry")
    models_sub = p.add_subparsers(dest="models_command", required=True)
    m = models_sub.add_parser("list", help="list registered model versions")
    m.add_argument("--limit", type=int, default=20)
    m.set_defaults(func=cmd_models_list)
    m = models_sub.add_parser("activate", help="activate (roll back to) a model version")
    m.add_argument("version")
    m.set_defaults(func=cmd_models_activate)

    p = sub.add_parser("monitor", help="print the monitoring summary")
    p.add_argument("--prometheus", action="store_true", help="Prometheus text format")
    p.set_defaults(func=cmd_monitor)

    p = sub.add_parser("serve", help="run the FastAPI service")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
