#!/usr/bin/env python3
"""Render event sessionization from a tagged Git package outside dbt Hub."""

import sys
from pathlib import Path

from dbt_run_macro import render


def render_sql() -> str:
    template = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    return render(
        template,
        ["git+https://github.com/datooine/dbt-event-patterns.git@0.1.0"],
        "bigquery",
        vars={"inactivity_seconds": 300},
    )


if __name__ == "__main__":
    sys.stdout.write(render_sql())
