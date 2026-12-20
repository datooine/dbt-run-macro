#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro "$script_dir/generate_surrogate_key.sql" \
  --adapter bigquery --macros "$script_dir/generate_surrogate_key.macros.json"
