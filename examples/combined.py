#!/usr/bin/env python3
"""Render repeated calls and multiple dbt-utils macros in one SQL template."""

import sys
from pathlib import Path

from dbt_run_macro import render


def render_sql() -> str:
    template = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    return render(
        template,
        ["dbt-labs/dbt_utils@1.4.1"],
        "bigquery",
        vars={"minimum_quantity": 0},
    )


if __name__ == "__main__":
    sys.stdout.write(render_sql())
