#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro "$script_dir/combined.sql" \
  --adapter bigquery --macros "$script_dir/combined.macros.json" \
  --context "$script_dir/combined.context.json"
