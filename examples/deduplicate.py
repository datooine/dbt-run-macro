#!/usr/bin/env python3
"""Render a dbt-utils query with an explicitly placed input CTE."""

import sys
from pathlib import Path

from dbt_run_macro import render


def render_sql() -> str:
    template = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    return render(
        template,
        [{"name": "deduplicate", "package": "dbt-labs/dbt_utils@1.4.1"}],
        "bigquery",
        context={
            "updates": {
                "$cte": (
                    "SELECT 1 AS customer_id, 10 AS updated_at "
                    "UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30"
                ),
            },
        },
    )


if __name__ == "__main__":
    sys.stdout.write(render_sql())
