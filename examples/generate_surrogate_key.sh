#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -P "$(dirname "$0")" && pwd)

exec dbt-run-macro generate_surrogate_key dbt-labs/dbt_utils@1.4.1 bigquery \
  --args '{"field_list":["customer_id","order_id"]}' \
  --template "$script_dir/generate_surrogate_key.sql"
