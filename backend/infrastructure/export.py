from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any, List, Optional, Sequence

import matplotlib

matplotlib.use("Agg")
import pandas as pd
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

CSV_DELIMITER = ";"


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def _truncate(value: Any, limit: int = 48) -> str:
    text = _text(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _ts(value: Any) -> str:
    if value is None:
        return ""
    try:
        return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return _text(value)


def _number(value: Any, digits: int = 2) -> str:
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return _text(value)


def _verdict(row: dict[str, Any]) -> str:
    if row.get("is_real_fault") is True:
        return "подтверждён"
    if row.get("is_real_fault") is False:
        return "ложная тревога"
    return "не проверен"


ALERT_HEADERS = [
    "Время",
    "Ряд",
    "Тип",
    "Статус",
    "Характер",
    "Evidence",
    "Проверка",
    "Комментарий",
]


def alert_matrix(rows: Sequence[dict[str, Any]]) -> List[List[str]]:
    return [
        [
            _ts(row.get("ts")),
            _truncate(row.get("name"), 28),
            _text(row.get("alert_type")),
            _text(row.get("status")),
            _text(row.get("deviation_kind")),
            _number(row.get("evidence")),
            _verdict(row),
            _truncate(row.get("comment"), 38),
        ]
        for row in rows
    ]


def _csv_bytes(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=CSV_DELIMITER, lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def alerts_csv(rows: Sequence[dict[str, Any]]) -> bytes:
    return _csv_bytes(ALERT_HEADERS, alert_matrix(rows))


def _pdf_bytes(
    title: str,
    subtitle: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    rows_per_page: int = 22,
    landscape: bool = True,
    col_widths: Optional[Sequence[float]] = None,
) -> bytes:
    buffer = io.BytesIO()
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    size = (11.69, 8.27) if landscape else (8.27, 11.69)
    total_pages = max(1, (len(rows) + rows_per_page - 1) // rows_per_page)

    with PdfPages(buffer) as pdf:
        for index in range(total_pages):
            start = index * rows_per_page
            chunk = list(rows[start : start + rows_per_page])
            if not chunk:
                chunk = [["Нет данных"] + [""] * (len(headers) - 1)]

            figure = Figure(figsize=size)
            axes = figure.add_axes([0.03, 0.07, 0.94, 0.80])
            axes.axis("off")

            figure.text(0.03, 0.94, title, fontsize=15, fontweight="bold", color="#1f2937")
            figure.text(0.03, 0.905, subtitle, fontsize=9, color="#4b5563")
            figure.text(
                0.03,
                0.03,
                f"Сформировано: {generated}    Страница {index + 1} из {total_pages}",
                fontsize=8,
                color="#6b7280",
            )

            widths = None
            if col_widths:
                total = sum(col_widths)
                widths = [value / total for value in col_widths]
            table = axes.table(
                cellText=chunk,
                colLabels=list(headers),
                loc="upper center",
                cellLoc="left",
                colLoc="left",
                colWidths=widths,
            )
            table.auto_set_font_size(False)
            table.set_fontsize(8)
            if widths is None:
                table.auto_set_column_width(col=list(range(len(headers))))
            table.scale(1.0, 1.35)

            for (row_index, _column), cell in table.get_celld().items():
                cell.set_edgecolor("#d1d5db")
                cell.set_linewidth(0.6)
                if row_index == 0:
                    cell.set_facecolor("#1f3a6e")
                    cell.set_text_props(color="white", fontweight="bold")
                elif row_index % 2 == 0:
                    cell.set_facecolor("#f3f6fc")
                else:
                    cell.set_facecolor("#ffffff")

            pdf.savefig(figure)

    return buffer.getvalue()


def alerts_pdf(rows: Sequence[dict[str, Any]], subtitle: str = "") -> bytes:
    return _pdf_bytes(
        "Отчёт по тревогам",
        subtitle,
        ALERT_HEADERS,
        alert_matrix(rows),
        rows_per_page=20,
        landscape=True,
        col_widths=[0.10, 0.16, 0.08, 0.09, 0.10, 0.07, 0.11, 0.29],
    )
