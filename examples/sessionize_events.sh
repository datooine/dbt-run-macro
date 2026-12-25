#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro "$script_dir/sessionize_events.sql" \
  --adapter bigquery \
  --packages git+https://github.com/datooine/dbt-event-patterns.git@0.1.0 \
  --vars '{"inactivity_seconds": 300}'
