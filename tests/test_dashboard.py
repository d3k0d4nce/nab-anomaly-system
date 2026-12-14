from pathlib import Path

from backend.web.views import (
    _alert_rows,
    _kpis,
    alert_filters_html,
    alert_range_text,
    dashboard_html,
    pagination_html,
)

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"
CSS = (FRONTEND_DIR / "static" / "css" / "dashboard.css").read_text(encoding="utf-8")
JS = (FRONTEND_DIR / "static" / "js" / "dashboard.js").read_text(encoding="utf-8")


def alert(**overrides):
    row = {
        "alert_id": 7,
        "alert_type": "WARNING",
        "status": "OPEN",
        "deviation_kind": "level_shift",
        "evidence": 6.5,
        "response_limit_min": 5,
        "ts": "2020-01-01 00:00:00",
        "name": "series",
        "check_id": None,
        "is_real_fault": None,
        "comment": None,
    }
    row.update(overrides)
    return row


def test_open_alert_only_has_ack_action():
    html = _alert_rows([alert()], can_operate=True)
    assert "alertAck(7)" in html
    assert "alertCheck(7, true)" not in html
    assert "alertCheck(7, false)" not in html
    assert "alertClose(7)" not in html


def test_acknowledged_alert_has_check_actions():
    html = _alert_rows([alert(status="ACKNOWLEDGED")], can_operate=True)
    assert "alertAck(7)" not in html
    assert "alertCheck(7, true)" in html
    assert "alertCheck(7, false)" in html
    assert "alertClose(7)" not in html


def test_read_only_user_has_no_alert_actions():
    html = _alert_rows([alert()], can_operate=False)
    assert "alertAck" not in html
    assert "alertCheck" not in html
    assert "только" not in html


def test_confirmed_alert_can_be_closed():
    html = _alert_rows(
        [
            alert(
                status="ACKNOWLEDGED",
                check_id=1,
                is_real_fault=True,
                comment="диск перегрет",
            )
        ],
        can_operate=True,
    )
    assert "confirmed" in html
    assert "alertClose(7)" in html
    assert "alertCheck" not in html


def test_false_alarm_is_closed_and_has_no_more_actions():
    html = _alert_rows(
        [alert(status="CLOSED", check_id=2, is_real_fault=False)],
        can_operate=True,
    )
    assert "false alarm" in html
    assert "alertCheck" not in html
    assert "alertClose" not in html


def test_kpis_include_operational_stats():
    html = _kpis(
        {
            "alerts": 10,
            "open_alerts": 3,
            "acknowledged_alerts": 2,
            "confirmed": 4,
            "confirmed_warnings": 3,
            "confirmed_incidents": 1,
            "false_alarms": 2,
            "checks": 6,
            "avg_response_min": 12.34,
        }
    )
    assert "12.3 мин" in html
    assert "W: 3 / I: 1" in html
    assert "ложное срабатывание" in html


def test_alert_range_text_uses_page_size():
    assert alert_range_text(1, 37) == "1–10 из 37"
    assert alert_range_text(2, 37) == "11–20 из 37"
    assert alert_range_text(1, 0) == "0 из 0"


def test_pagination_preserves_filters():
    html = pagination_html(
        2,
        37,
        {"status": "ACTIVE", "alert_type": "INCIDENT", "series": "nyc_taxi"},
    )
    assert "Страница 2 из 4" in html
    assert "status=ACTIVE" in html
    assert "alert_type=INCIDENT" in html
    assert "series=nyc_taxi" in html
    assert "page=3" in html


def test_alert_filters_mark_current_values():
    html = alert_filters_html(
        {"status": "ACTIVE", "alert_type": "INCIDENT", "series": "nyc_taxi"},
        ["nyc_taxi", "other"],
    )
    assert '<option value="ACTIVE" selected>' in html
    assert '<option value="INCIDENT" selected>' in html
    assert '<option value="nyc_taxi" selected>' in html


def test_manual_point_and_footer_visibility():
    kwargs = {
        "user": {"full_name": "Пользователь", "login": "user", "role": "operator"},
        "series_names": ["series"],
        "selected": "series",
        "alerts": [],
        "counts": {},
    }
    operator_html = dashboard_html(can_observe=False, can_operate=True, **kwargs)
    assert "Ручная точка" not in operator_html
    assert "Данные: NAB / PostgreSQL" not in operator_html
    assert 'href="/sandbox"' not in operator_html

    admin_html = dashboard_html(can_observe=True, can_operate=True, **kwargs)
    assert "Ручная точка" in admin_html
    assert 'href="/sandbox"' in admin_html


def test_reports_block_is_available_for_all_roles_and_keeps_filters():
    kwargs = {
        "user": {"full_name": "Пользователь", "login": "user", "role": "operator"},
        "series_names": ["series"],
        "selected": "series",
        "alerts": [],
        "counts": {},
        "filters": {"status": "ACTIVE", "alert_type": "all", "series": "all"},
    }
    html = dashboard_html(
        can_observe=False,
        can_operate=True,
        date_min="2014-01-01",
        date_max="2014-04-30",
        **kwargs,
    )
    assert "Отчёты" in html
    assert "/reports/alerts.csv?status=ACTIVE" in html
    assert "/reports/alerts.pdf?status=ACTIVE" in html
    assert "/reports/alerts.xlsx" not in html
    assert "/reports/quality" not in html
    assert 'class="report-fields"' in html
    assert "grid-template-columns: repeat(4, minmax(0, 1fr))" in CSS
    assert 'class="report-quick"' in html
    assert 'class="report-quick-label"' in html
    assert 'id="report-series"' in html
    assert 'id="report-from"' in html
    assert 'id="report-to"' in html
    assert 'data-date-max="2014-04-30"' in html
    assert 'data-report-days="30"' in html
    assert html.count('class="report-card"') == 2
    assert "PDF и XLSX собираются в JasperReports" not in html
    assert "Качество детекции" not in html
    assert 'id="stat-rows"' not in html
    assert 'id="toast"' in html
    assert '<link rel="stylesheet" href="/static/css/dashboard.css">' in html
    assert '<script src="/static/js/dashboard.js" defer></script>' in html
    assert "background: #ffffff; color: #111827" in CSS
    assert ".toast.toast-error" in CSS
    assert "function showToast" in JS
    assert "async function downloadReport" in JS
    assert "cache: 'no-store'" in JS
    assert "link.addEventListener('click', downloadReport)" in JS


def test_chart_series_is_separate_from_alert_filter():
    html = dashboard_html(
        user={"full_name": "Пользователь", "login": "user", "role": "operator"},
        series_names=["series", "other"],
        selected="series",
        alerts=[],
        counts={},
        can_observe=False,
        can_operate=True,
        filters={"status": "all", "alert_type": "all", "series": "other"},
    )
    assert "get('chart_series')" in JS
    assert "url.searchParams.set('chart_series'" in JS
    assert "withChartParam(query ? '/?' + query : '/')" in JS


def test_reports_block_has_dedicated_series_selector():
    html = dashboard_html(
        user={"full_name": "Пользователь", "login": "user", "role": "operator"},
        series_names=["series", "other"],
        selected="series",
        alerts=[],
        counts={},
        can_observe=False,
        can_operate=True,
        filters={"status": "all", "alert_type": "all", "series": "other"},
        series_date_ranges={
            "other": {"date_min": "2014-02-01", "date_max": "2014-02-19"},
        },
    )
    assert '<select id="report-series">' in html
    assert '<option value="other" selected' in html
    assert 'data-date-min="2014-02-01"' in html
    assert 'data-date-max="2014-02-19"' in html
    assert "/reports/alerts.pdf?series=other" in html
    assert "/reports/quality" not in html
    assert "function selectedReportRange()" in JS
    assert "function resetReportPeriod()" in JS
    assert "reportSeries.addEventListener('change', resetReportPeriod)" in JS
    assert "syncReportDateLimits()" in JS


def test_admin_sees_users_block_with_form_and_table():
    kwargs = {
        "user": {"full_name": "Администратор", "login": "admin", "role": "admin"},
        "series_names": ["series"],
        "selected": "series",
        "alerts": [],
        "counts": {},
    }
    html = dashboard_html(
        can_observe=True,
        can_operate=True,
        users=[
            {
                "engineer_id": 2,
                "full_name": "Новый Оператор",
                "login": "newbie",
                "contact": "new@example.com",
                "role": "operator",
                "is_active": True,
                "is_on_duty": True,
                "created_at": "2020-01-01 00:00:00",
            }
        ],
        can_manage_users=True,
        **kwargs,
    )
    assert "Пользователи" in html
    assert "createOperator(event)" in JS
    assert "newbie" in html
    assert "new@example.com" in html
    assert "userSetActive(2, false)" in html
    assert "userDelete(2)" in html
    assert "На смене" in html


def test_inactive_user_has_activate_action():
    html = dashboard_html(
        user={"full_name": "Администратор", "login": "admin", "role": "admin", "engineer_id": 2},
        series_names=["series"],
        selected="series",
        alerts=[],
        counts={},
        can_observe=True,
        can_operate=True,
        users=[
            {
                "engineer_id": 5,
                "full_name": "Отключённый Оператор",
                "login": "inactive",
                "contact": "",
                "role": "operator",
                "is_active": False,
                "is_on_duty": False,
                "created_at": "2020-01-01 00:00:00",
            }
        ],
        can_manage_users=True,
    )
    assert "userSetActive(5, true)" in html
    assert "userSetActive(5, false)" not in html
    assert "userDelete(5)" in html


def test_current_user_cannot_manage_self_in_users_block():
    html = dashboard_html(
        user={"full_name": "Администратор", "login": "admin", "role": "admin", "engineer_id": 2},
        series_names=["series"],
        selected="series",
        alerts=[],
        counts={},
        can_observe=True,
        can_operate=True,
        users=[
            {
                "engineer_id": 2,
                "full_name": "Администратор",
                "login": "admin",
                "contact": "",
                "role": "admin",
                "is_active": True,
                "is_on_duty": True,
                "created_at": "2020-01-01 00:00:00",
            }
        ],
        can_manage_users=True,
    )
    assert "это вы" in html
    assert "userSetActive(2" not in html
    assert "userDelete(2)" not in html


def test_operator_does_not_see_users_block():
    kwargs = {
        "user": {"full_name": "Пользователь", "login": "user", "role": "operator"},
        "series_names": ["series"],
        "selected": "series",
        "alerts": [],
        "counts": {},
    }
    html = dashboard_html(can_observe=False, can_operate=True, **kwargs)
    assert "Пользователи" not in html
    assert 'id="user-full-name"' not in html
