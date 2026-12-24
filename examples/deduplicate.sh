#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro "$script_dir/deduplicate.sql" \
  --adapter bigquery --packages "$script_dir/packages.json"
