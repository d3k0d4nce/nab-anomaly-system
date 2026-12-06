from pathlib import Path

JASPER_DIR = Path(__file__).resolve().parents[1] / "backend" / "src" / "nab_system" / "infrastructure" / "jasper"


def test_pdf_template_keeps_charts():
    text = (JASPER_DIR / "alerts_report.jrxml").read_text(encoding="utf-8")
    assert "<barChart>" in text
