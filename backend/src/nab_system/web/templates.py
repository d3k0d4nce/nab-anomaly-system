from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from string import Template
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[4]
FRONTEND_DIR = Path(os.getenv("NAB_FRONTEND_DIR", PROJECT_ROOT / "frontend"))


@lru_cache(maxsize=None)
def _template(name: str) -> Template:
    path = FRONTEND_DIR / "templates" / name
    return Template(path.read_text(encoding="utf-8"))


def render_template(name: str, **context: Any) -> str:
    return _template(name).substitute(**context)
