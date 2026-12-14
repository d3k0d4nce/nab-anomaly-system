from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlencode

from ..infrastructure.repository import normalize_ts
from .templates import render_template

ALERT_PAGE_SIZE = 10


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _fmt_ts(value: Any) -> str:
    if value is None:
        return ""
    ts = normalize_ts(value)
    return ts.strftime("%Y-%m-%d %H:%M")


def _series_options(names: Sequence[str], selected: str) -> str:
    out = []
    for name in names:
        attr = " selected" if name == selected else ""
        out.append(f'<option value="{_esc(name)}"{attr}>{_esc(name)}</option>')
    return "".join(out)


def _kpis(counts: Dict[str, Any]) -> str:
    avg_response = counts.get("avg_response_min")
    avg_text = f"{float(avg_response):.1f} мин" if avg_response is not None else "—"
    cards = [
        (
            "Активных",
            counts.get("active_alerts", counts.get("open_alerts", 0)),
            f"OPEN: {counts.get('open_alerts', 0)} · ACK: {counts.get('acknowledged_alerts', 0)}",
        ),
        (
            "Подтверждено",
            counts.get("confirmed", 0),
            f"W: {counts.get('confirmed_warnings', 0)} / I: {counts.get('confirmed_incidents', 0)}",
        ),
        ("Ложных", counts.get("false_alarms", 0), "ложное срабатывание"),
        ("Средняя реакция", avg_text, f"проверок: {counts.get('checks', 0)}"),
    ]
    return "".join(
        f'<div class="card kpi"><div class="label">{_esc(label)}</div>'
        f'<div class="value">{_esc(value)}</div><div class="hint">{_esc(hint)}</div></div>'
        for label, value, hint in cards
    )


def _check_cell(a: Dict[str, Any]) -> str:
    if a.get("check_id") is None:
        return '<span class="muted">—</span>'
    if a.get("is_real_fault"):
        verdict = '<span class="pill inc">confirmed</span>'
    else:
        verdict = '<span class="pill ok">false alarm</span>'
    comment = a.get("comment")
    tail = f'<div class="muted">{_esc(comment)}</div>' if comment else ""
    return verdict + tail


def _action_cell(a: Dict[str, Any], can_operate: bool) -> str:
    if not can_operate:
        return '<span class="muted">—</span>'
    alert_id = int(a.get("alert_id") or 0)
    status = str(a.get("status") or "")
    checked = a.get("check_id") is not None
    buttons: List[str] = []
    if status == "OPEN":
        buttons.append(
            f'<button class="ghost" type="button" onclick="alertAck({alert_id})">В работу</button>'
        )
    elif status == "ACKNOWLEDGED":
        if not checked:
            buttons.append(
                f'<button class="ghost" type="button" onclick="alertCheck({alert_id}, true)">Реальный сбой</button>'
            )
            buttons.append(
                f'<button class="ghost" type="button" onclick="alertCheck({alert_id}, false)">Ложная тревога</button>'
            )
        elif a.get("is_real_fault"):
            buttons.append(
                f'<button class="ghost" type="button" onclick="alertClose({alert_id})">Закрыть</button>'
            )
    return '<div class="actions">' + "".join(buttons) + "</div>" if buttons else '<span class="muted">—</span>'


def _alert_rows(alerts: Sequence[Dict[str, Any]], can_operate: bool) -> str:
    rows = []
    for a in alerts:
        kind = "inc" if a.get("alert_type") == "INCIDENT" else "warn"
        status = str(a.get("status") or "")
        status_cls = "ok" if status == "CLOSED" else "warn"
        rows.append(
            "<tr>"
            f"<td>{_esc(_fmt_ts(a.get('ts')))}</td>"
            f"<td>{_esc(a.get('name'))}</td>"
            f'<td><span class="pill {kind}">{_esc(a.get("alert_type"))}</span></td>'
            f'<td><span class="pill {status_cls}">{_esc(status)}</span></td>'
            f"<td>{_esc(a.get('deviation_kind'))}</td>"
            f"<td>{float(a.get('evidence') or 0):.2f}</td>"
            f"<td>{_esc(a.get('response_limit_min'))} мин</td>"
            f"<td>{_check_cell(a)}</td>"
            f"<td>{_action_cell(a, can_operate)}</td>"
            "</tr>"
        )
    return "".join(rows) or '<tr><td colspan="9" class="muted">Пока нет алертов</td></tr>'


def alert_range_text(page: int, total: int, page_size: int = ALERT_PAGE_SIZE) -> str:
    if total <= 0:
        return "0 из 0"
    start = (max(1, page) - 1) * page_size + 1
    end = min(total, start + page_size - 1)
    return f"{start}–{end} из {total}"


def _alert_filter_params(filters: Dict[str, str]) -> List[tuple[str, str]]:
    params = []
    for key in ("status", "alert_type", "series"):
        value = filters.get(key)
        if value and value != "all":
            params.append((key, value))
    return params


def _alerts_url(
    page: int,
    filters: Dict[str, str],
) -> str:
    params = _alert_filter_params(filters)
    if page > 1:
        params.append(("page", str(page)))
    query = urlencode(params)
    return "/?" + query if query else "/"


def _pagination_block(page: int, total: int, page_size: int, url_for) -> str:
    pages = max(1, (total + page_size - 1) // page_size)
    if pages <= 1:
        return ""
    page = min(max(1, page), pages)

    def item(label: str, target: Optional[int], active: bool = False) -> str:
        if active:
            return f'<span class="active">{_esc(label)}</span>'
        if target is None:
            return f'<span class="disabled">{_esc(label)}</span>'
        return f'<a href="{_esc(url_for(target))}">{_esc(label)}</a>'

    items = [item("←", None if page <= 1 else page - 1)]
    start = max(1, page - 2)
    end = min(pages, start + 4)
    start = max(1, end - 4)
    for number in range(start, end + 1):
        items.append(item(str(number), number, active=number == page))
    items.append(item("→", None if page >= pages else page + 1))
    items.append(f'<span class="muted">Страница {page} из {pages}</span>')
    return '<div class="pagination">' + "".join(items) + "</div>"


def pagination_html(
    page: int,
    total: int,
    filters: Dict[str, str],
    page_size: int = ALERT_PAGE_SIZE,
) -> str:
    return _pagination_block(
        page,
        total,
        page_size,
        lambda target: _alerts_url(target, filters),
    )


def _select_options(
    options: Sequence[tuple[str, str]],
    current: str,
) -> str:
    return "".join(
        f'<option value="{_esc(value)}"'
        + (" selected" if value == current else "")
        + f">{_esc(label)}</option>"
        for value, label in options
    )


def alert_filters_html(filters: Dict[str, str], series_names: Sequence[str]) -> str:
    status_options = [
        ("all", "Все статусы"),
        ("ACTIVE", "Активные (OPEN + ACK)"),
        ("OPEN", "OPEN"),
        ("ACKNOWLEDGED", "ACKNOWLEDGED"),
        ("CLOSED", "CLOSED"),
    ]
    type_options = [
        ("all", "Все типы"),
        ("WARNING", "WARNING"),
        ("INCIDENT", "INCIDENT"),
    ]
    series_options = [("all", "Все ряды")] + [(name, name) for name in series_names]
    return (
        '<form id="alert-filters" class="filters" method="get" action="/">'
        + '<div class="filter-field"><label for="filter-status">Статус</label>'
        + '<select id="filter-status" name="status">'
        + _select_options(status_options, filters.get("status", "all"))
        + "</select></div>"
        + '<div class="filter-field"><label for="filter-type">Тип</label>'
        + '<select id="filter-type" name="alert_type">'
        + _select_options(type_options, filters.get("alert_type", "all"))
        + "</select></div>"
        + '<div class="filter-field"><label for="filter-series">Ряд</label>'
        + '<select id="filter-series" name="series">'
        + _select_options(series_options, filters.get("series", "all"))
        + "</select></div>"
        + '<div class="filter-actions">'
        + '<button type="submit" class="filter-apply">Применить</button>'
        + '<a class="filter-reset" href="/">Сбросить</a>'
        + "</div>"
        + "</form>"
    )


def kpis_html(counts: Dict[str, Any]) -> str:
    return _kpis(counts)


def alert_rows_html(alerts: Sequence[Dict[str, Any]], can_operate: bool) -> str:
    return _alert_rows(alerts, can_operate)


def _report_series_options(
    series_names: Sequence[str],
    selected: str,
    date_ranges: Dict[str, Dict[str, str]],
    date_min: Optional[str],
    date_max: Optional[str],
) -> str:
    options = [
        f'<option value="all"'
        f'{" selected" if selected == "all" else ""}'
        f' data-date-min="{_esc(date_min or "")}"'
        f' data-date-max="{_esc(date_max or "")}">Все ряды</option>'
    ]
    for name in series_names:
        item = date_ranges.get(name, {})
        options.append(
            f'<option value="{_esc(name)}"'
            f'{" selected" if name == selected else ""}'
            f' data-date-min="{_esc(item.get("date_min", ""))}"'
            f' data-date-max="{_esc(item.get("date_max", ""))}">{_esc(name)}</option>'
        )
    return "".join(options)


def _reports_block(
    filters: Dict[str, str],
    series_names: Sequence[str],
    date_min: Optional[str] = None,
    date_max: Optional[str] = None,
    series_date_ranges: Optional[Dict[str, Dict[str, str]]] = None,
) -> str:
    selected_series = filters.get("series") or "all"
    if selected_series != "all" and selected_series not in series_names:
        selected_series = "all"
    alert_params = [
        (key, value)
        for key, value in _alert_filter_params(filters)
        if key != "series"
    ]
    if selected_series != "all":
        alert_params.append(("series", selected_series))
    params = urlencode(alert_params)
    suffix = "?" + params if params else ""
    series_options = _report_series_options(
        series_names,
        selected_series,
        series_date_ranges or {},
        date_min,
        date_max,
    )
    links = [
        ("/reports/alerts.pdf", "PDF", "Печатная версия", "pdf"),
        ("/reports/alerts.csv", "CSV", "Сырые данные", "csv"),
    ]
    items = []
    for base, fmt, hint, kind in links:
        items.append(
            f'<a class="report-card" data-report-base="{_esc(base)}" '
            f'href="{_esc(base + suffix)}">'
            f'<span class="report-format format-{kind}">{fmt}</span>'
            f'<span class="report-copy"><strong>Алерты</strong>'
            f'<span>{hint}</span></span></a>'
        )
    items_html = "".join(items)
    min_attr = f' min="{_esc(date_min)}"' if date_min else ""
    max_attr = f' max="{_esc(date_max)}"' if date_max else ""
    return (
        f'<div class="section card" id="report-block" '
        f'data-date-min="{_esc(date_min)}" data-date-max="{_esc(date_max)}">'
        '<div class="report-head"><h2>Отчёты</h2>'
        '<p>Выгрузка алертов за выбранный период</p></div>'
        '<div class="report-filters">'
        '<div class="report-fields">'
        f'<div><label for="report-series">Ряд</label>'
        f'<select id="report-series">{series_options}</select></div>'
        f'<div><label for="report-from">Период с</label>'
        f'<input type="date" id="report-from"{min_attr}{max_attr}></div>'
        f'<div><label for="report-to">Период по</label>'
        f'<input type="date" id="report-to"{min_attr}{max_attr}></div>'
        '<div class="report-quick">'
        '<span class="report-quick-label">Быстрый выбор</span>'
        '<div class="report-presets">'
        '<button type="button" data-report-days="7" title="Относительно последней тревоги">7 дней</button>'
        '<button type="button" data-report-days="30" title="Относительно последней тревоги">30 дней</button>'
        '<button type="button" data-report-days="90" title="Относительно последней тревоги">90 дней</button>'
        '<button type="button" data-report-clear="1" title="Весь период">Всё</button>'
        "</div></div></div></div>"
        '<div class="report-actions">'
        + items_html
        + "</div></div>"
    )


def _user_actions(item: Dict[str, Any], current_user_id: Optional[int]) -> str:
    engineer_id = item.get("engineer_id")
    if current_user_id is not None and int(engineer_id or 0) == int(current_user_id):
        return '<span class="muted">это вы</span>'
    buttons = []
    if item.get("is_active"):
        buttons.append(
            f'<button class="ghost" type="button" onclick="userSetActive({int(engineer_id)}, false)">'
            "Деактивировать</button>"
        )
    else:
        buttons.append(
            f'<button class="ghost" type="button" onclick="userSetActive({int(engineer_id)}, true)">'
            "Активировать</button>"
        )
    buttons.append(
        f'<button class="ghost" type="button" onclick="userDelete({int(engineer_id)})">'
        "Удалить</button>"
    )
    return '<div class="actions">' + "".join(buttons) + "</div>"


def _users_block(
    users: Sequence[Dict[str, Any]], current_user_id: Optional[int] = None
) -> str:
    role_labels = {"operator": "дежурный", "admin": "администратор"}
    rows = []
    for item in users:
        rows.append(
            "<tr>"
            f"<td>{_esc(item.get('engineer_id'))}</td>"
            f"<td>{_esc(item.get('full_name'))}</td>"
            f"<td>{_esc(item.get('login'))}</td>"
            f"<td>{_esc(item.get('contact'))}</td>"
            f"<td>{_esc(role_labels.get(str(item.get('role')), item.get('role')))}</td>"
            f"<td>{'да' if item.get('is_active') else 'нет'}</td>"
            f"<td>{'да' if item.get('is_on_duty') else 'нет'}</td>"
            f"<td>{_fmt_ts(item.get('created_at'))}</td>"
            f"<td>{_user_actions(item, current_user_id)}</td>"
            "</tr>"
        )
    body = "".join(rows) or (
        '<tr><td colspan="9" class="muted">Пользователей пока нет</td></tr>'
    )
    return (
        '<div class="section card"><h2>Пользователи</h2>'
        '<p class="muted" style="font-size:12px;margin-top:0;">'
        "Новый пользователь создаётся с ролью «дежурный оператор». "
        "«На смене» включается при входе и выключается при выходе.</p>"
        '<form class="users-form" onsubmit="createOperator(event)">'
        '<div><label for="user-full-name">ФИО</label>'
        '<input id="user-full-name" maxlength="120" autocomplete="off" required></div>'
        '<div><label for="user-login">Логин</label>'
        '<input id="user-login" maxlength="32" autocomplete="off" required></div>'
        '<div><label for="user-password">Пароль</label>'
        '<input id="user-password" type="password" minlength="8" maxlength="128" '
        'autocomplete="new-password" required></div>'
        '<div><label for="user-contact">Контакт</label>'
        '<input id="user-contact" maxlength="120" placeholder="телефон или email"></div>'
        '<div><button type="submit">Создать</button></div>'
        "</form>"
        '<pre id="user-result" class="muted">Результат появится здесь.</pre>'
        "<table><thead><tr><th>ID</th><th>ФИО</th><th>Логин</th><th>Контакт</th>"
        "<th>Роль</th><th>Активен</th><th>На смене</th><th>Создан</th>"
        "<th>Действия</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
    )


def dashboard_html(
    user: Dict[str, Any],
    series_names: Sequence[str],
    selected: str,
    alerts: Sequence[Dict[str, Any]],
    counts: Dict[str, Any],
    can_observe: bool,
    can_operate: Optional[bool] = None,
    filters: Optional[Dict[str, str]] = None,
    page: int = 1,
    total_alerts: Optional[int] = None,
    page_size: int = ALERT_PAGE_SIZE,
    users: Optional[Sequence[Dict[str, Any]]] = None,
    can_manage_users: Optional[bool] = None,
    date_min: Optional[str] = None,
    date_max: Optional[str] = None,
    series_date_ranges: Optional[Dict[str, Dict[str, str]]] = None,
) -> str:
    filters = filters or {"status": "all", "alert_type": "all", "series": "all"}
    total_alerts = len(alerts) if total_alerts is None else total_alerts
    can_operate = can_observe if can_operate is None else can_operate
    can_manage_users = can_observe if can_manage_users is None else can_manage_users
    observe_block = ""
    if can_observe:
        observe_block = (
            '<div class="section card"><h2>Ручная точка</h2>'
            '<form class="observe" onsubmit="sendPoint(event)">'
            '<div><label>Ряд</label><select id="observe-series">'
            + _series_options(series_names, selected)
            + "</select></div>"
            '<div><label>Время (ISO)</label><input id="observe-ts" placeholder="2014-03-18 22:41:00" required></div>'
            '<div><label>Значение</label><input id="observe-value" type="number" step="any" required></div>'
            '<div style="grid-column: 1 / -1;"><button type="submit">Отправить</button></div>'
            "</form>"
            '<pre id="observe-result" class="muted">Результат появится здесь.</pre></div>'
        )
    users_block = (
        _users_block(users or [], user.get("engineer_id"))
        if can_manage_users
        else ""
    )
    sandbox_nav = '<a href="/sandbox">Песочница</a>' if can_observe else ""
    return render_template(
        "dashboard.html",
        user_name=_esc(user.get("full_name") or user.get("login")),
        role=_esc(
            {"operator": "дежурный", "admin": "администратор"}.get(
                str(user.get("role")), user.get("role")
            )
        ),
        kpis=_kpis(counts),
        series_options=_series_options(series_names, selected),
        chart_src="/chart/" + html.escape(selected, quote=True) + ".png",
        observe_block=observe_block,
        reports_block=_reports_block(
            filters,
            series_names,
            date_min,
            date_max,
            series_date_ranges,
        ),
        users_block=users_block,
        alert_count=alert_range_text(page, total_alerts, page_size),
        alert_filters=alert_filters_html(filters, series_names),
        alert_rows=_alert_rows(alerts, can_operate),
        pagination=pagination_html(page, total_alerts, filters, page_size),
        sandbox_nav=sandbox_nav,
    )


def login_html(error: Optional[str] = None, next_url: str = "/") -> str:
    error_block = f'<div class="error">{_esc(error)}</div>' if error else ""
    return render_template("login.html", error=error_block, next_url=_esc(next_url))
