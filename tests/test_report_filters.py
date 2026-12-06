from datetime import date

import pytest
from fastapi import HTTPException

from nab_system.infrastructure.repository import _alert_filter_sql
from nab_system.services.reports import period_label, report_period, require_report_data


def test_alert_filter_includes_inclusive_date_period():
    where, params = _alert_filter_sql(
        date_from=date(2014, 1, 1), date_to=date(2014, 1, 31)
    )
    assert "o.ts >= %s" in where
    assert "o.ts < %s" in where
    assert params == [date(2014, 1, 1), date(2014, 2, 1)]


def test_alert_filter_combines_period_and_existing_filters():
    where, params = _alert_filter_sql(
        status="OPEN",
        alert_type="INCIDENT",
        series="nyc_taxi",
        date_from=date(2014, 3, 1),
    )
    assert "a.status = %s" in where
    assert "a.alert_type = %s" in where
    assert "ts.name = %s" in where
    assert params == ["OPEN", "INCIDENT", "nyc_taxi", date(2014, 3, 1)]


def test_report_period_parses_and_validates_dates():
    start, end = report_period("2014-01-01", "2014-01-31")
    assert start == date(2014, 1, 1)
    assert end == date(2014, 1, 31)
    assert report_period("", "") == (None, None)


def test_report_period_rejects_bad_or_reversed_dates():
    with pytest.raises(HTTPException):
        report_period("not-a-date", "")
    with pytest.raises(HTTPException):
        report_period("2014-02-01", "2014-01-01")


def test_period_label_describes_open_ranges():
    assert period_label(None, None) == "весь интервал"
    assert period_label(date(2014, 1, 1), None) == "с 2014-01-01"
    assert period_label(None, date(2014, 1, 31)) == "по 2014-01-31"
    assert (
        period_label(date(2014, 1, 1), date(2014, 1, 31))
        == "2014-01-01 — 2014-01-31"
    )


def test_require_report_data_rejects_empty_report():
    with pytest.raises(HTTPException) as exc:
        require_report_data(False)
    assert exc.value.status_code == 404
    assert "Нет данных" in exc.value.detail
    require_report_data(True)
