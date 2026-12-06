from pathlib import Path

JASPER_DIR = Path(__file__).resolve().parents[1] / "src" / "nab_system" / "jasper"


def test_pdf_template_keeps_charts():
    text = (JASPER_DIR / "alerts_report.jrxml").read_text(encoding="utf-8")
    assert "<barChart>" in text
