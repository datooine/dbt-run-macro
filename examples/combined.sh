#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro "$script_dir/combined.sql" \
  --adapter bigquery --packages dbt-labs/dbt_utils@1.4.1 \
  --vars '{"minimum_quantity": 0}'
