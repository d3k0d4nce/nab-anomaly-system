from backend.web import sandbox_views as views

USER = {"login": "operator", "role": "operator"}


def report_payload():
    return {
        "generated_at": "2026-12-14T12:00:00",
        "base": {"name": "control", "step_seconds": 300, "rows": 4032},
        "settings": {"criticality": 3},
        "aggregate": {
            "scenarios": 4,
            "verified": 4,
            "verified_ratio": 1.0,
            "anomaly_scenarios": 3,
            "anomaly_detected": 3,
            "mean_latency_points": 0.33,
            "alerts": 3,
            "true_alerts": 3,
            "false_alerts": 0,
            "operator_minutes": 61.0,
            "wasted_minutes": 0.0,
            "error_cost_units": 0.0,
            "total_cost_units": 6.0,
        },
        "results": [
            {
                "title": "Всплеск нагрузки",
                "kind": "anomaly",
                "detected": True,
                "gap_status": "ok",
                "action": "INCIDENT",
                "latency_points": 0,
                "classified_as": ["seasonal"],
                "alerts": 1,
                "fp": 0,
                "fn": 0,
                "operator_minutes": 17.0,
                "error_cost_units": 0.0,
                "gap_ratio": 0.0,
                "max_gap_steps": 0,
                "psi_value": 0.33,
                "psi_status": "alert",
            },
            {
                "title": "Разрыв ряда",
                "kind": "data_quality",
                "detected": False,
                "gap_status": "alert",
                "action": None,
                "latency_points": None,
                "classified_as": [],
                "alerts": 0,
                "fp": 0,
                "fn": 0,
                "operator_minutes": 10.0,
                "error_cost_units": 0.0,
                "gap_ratio": 0.125,
                "max_gap_steps": 36,
                "psi_value": 0.10,
                "psi_status": "warn",
            },
        ],
    }


def test_sandbox_page_renders_report_and_escapes():
    html = views.sandbox_html(USER, report_payload())
    assert "<!doctype html>" in html.lower()
    assert "Всплеск нагрузки" in html
    assert "Разрыв ряда" in html
    assert "st-alert" in html
    assert "$" not in html


def test_sandbox_page_empty_state_has_instructions():
    html = views.sandbox_html(USER, None)
    assert "Отчёта пока нет" in html
    assert "Запустить тест" in html
    assert "$" not in html


def test_sandbox_page_has_admin_run_controls_and_history():
    history = [
        {
            "generated_at": "2026-12-14T12:00:00",
            "base": "control",
            "scenarios": 4,
            "trials": 12,
            "anomaly_detected": 9,
            "anomaly_trials": 9,
            "alerts": 13,
            "operator_minutes": 260.0,
            "error_cost_units": 4.0,
        }
    ]
    html = views.sandbox_html(
        USER,
        report_payload(),
        state={"status": "idle", "message": "Отчёт не запускался"},
        history=history,
    )
    assert 'id="run-sandbox"' in html
    assert "Запустить тест" in html
    assert "Детализация по прогонам" in html
    assert "История запусков" in html
    assert "14.12.2026 12:00" in html
    assert "$" not in html


def test_sandbox_page_shows_running_progress():
    html = views.sandbox_html(
        USER,
        report_payload(),
        state={
            "status": "running",
            "progress_done": 3,
            "progress_total": 12,
            "message": "Выполнено 3 из 12 прогонов",
        },
    )
    assert "Идёт тест" in html
    assert "disabled" in html
    assert "Выполнено 3 из 12 прогонов" in html
    assert 'id="sandbox-progress"' in html
