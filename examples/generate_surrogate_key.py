#!/usr/bin/env python3
"""Render a dbt-utils expression inside a complete SELECT statement."""

import sys
from pathlib import Path

from dbt_run_macro import invoke


def render() -> str:
    template = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    return invoke(
        "generate_surrogate_key",
        "dbt-labs/dbt_utils@1.4.1",
        "bigquery",
        args={"field_list": ["customer_id", "order_id"]},
        template=template,
    )


if __name__ == "__main__":
    sys.stdout.write(render())
