#!/usr/bin/env python3
"""Render a complete dbt-utils query using an automatically wrapped input CTE."""

import sys

from dbt_run_macro import invoke


def render() -> str:
    return invoke(
        "deduplicate",
        "dbt-labs/dbt_utils@1.4.1",
        "bigquery",
        args={
            "relation": {
                "$cte": (
                    "SELECT 1 AS customer_id, 10 AS updated_at "
                    "UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30"
                ),
            },
            "partition_by": "customer_id",
            "order_by": "updated_at DESC",
        },
    )


if __name__ == "__main__":
    sys.stdout.write(render())
