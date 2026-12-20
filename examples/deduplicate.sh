#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro "$script_dir/deduplicate.sql" \
  --adapter bigquery --macros "$script_dir/deduplicate.macros.json" \
  --context "$script_dir/deduplicate.context.json"
