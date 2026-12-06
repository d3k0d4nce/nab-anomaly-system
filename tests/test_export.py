from nab_system.infrastructure import export


def alert(**overrides):
    row = {
        "alert_id": 7,
        "alert_type": "WARNING",
        "status": "OPEN",
        "deviation_kind": "level_shift",
        "evidence": 6.5,
        "response_limit_min": 5,
        "ts": "2020-01-01 00:00:00",
        "name": "nyc_taxi",
        "is_real_fault": None,
        "comment": None,
    }
    row.update(overrides)
    return row


def test_alerts_csv_has_bom_semicolon_and_headers():
    payload = export.alerts_csv([alert(is_real_fault=True, comment="проверено")])
    assert payload.startswith(b"\xef\xbb\xbf")
    text = payload.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Время;Ряд;Тип;Статус")
    assert "nyc_taxi" in text
    assert "подтверждён" in text
    assert "проверено" in text


def test_alerts_pdf_is_valid_document():
    payload = export.alerts_pdf([alert()], "Строк: 1")
    assert payload.startswith(b"%PDF-")
    assert len(payload) > 1000
