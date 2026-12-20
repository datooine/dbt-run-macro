#!/usr/bin/env python3
"""Render a dbt-utils expression inside a complete SELECT statement."""

import sys
from pathlib import Path

from dbt_run_macro import render


def render_sql() -> str:
    template = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    return render(
        template,
        [{
            "name": "generate_surrogate_key",
            "alias": "surrogate_key",
            "package": "dbt-labs/dbt_utils@1.4.1",
        }],
        "bigquery",
    )


if __name__ == "__main__":
    sys.stdout.write(render_sql())
