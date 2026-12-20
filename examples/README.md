# Runnable dbt-utils examples

These demos use the public package `dbt-labs/dbt_utils@1.4.1`, pinned to a
v2-compatible release, with the BigQuery adapter. Each demo has a Python API
script and a shell script that invokes the actual `dbt-run-macro` CLI. Their
input data is inline, so neither demo needs a warehouse table or credentials.

The scripts compile SQL only. They do not execute the generated statements.
SQL goes to stdout and diagnostics go to stderr. Resolving the pinned Hub
package for the first time may require network access; later invocations can
reuse the dependency cache.

## Run the demos

From the repository root:

```sh
uv sync --locked

uv run --locked python examples/generate_surrogate_key.py > surrogate_keys.sql
uv run --locked sh examples/generate_surrogate_key.sh > surrogate_keys_cli.sql

uv run --locked python examples/deduplicate.py > deduplicated.sql
uv run --locked sh examples/deduplicate.sh > deduplicated_cli.sql
```

Remove the redirections to display SQL in the terminal. With `dbt-run-macro`
installed in an activated virtual environment, you can use `python` and a shell
directly, for example:

```sh
python examples/generate_surrogate_key.py > surrogate_keys.sql
bash examples/generate_surrogate_key.sh > surrogate_keys_cli.sql
```

The Python scripts work across platforms. The shell scripts require a POSIX
shell, such as `sh`, Bash, or Git Bash on Windows. The scripts locate sibling
files relative to themselves and work from any caller working directory. When
running outside the repository root, use the script's full path and an
environment where `dbt-run-macro` is installed; the `uv` commands above assume
the repository root.

## Expression macro with a custom template

[generate_surrogate_key.py](generate_surrogate_key.py) and
[generate_surrogate_key.sh](generate_surrogate_key.sh) call
`dbt_utils.generate_surrogate_key` with `customer_id` and `order_id` as its
`field_list`.

This macro returns a SQL expression. The sibling
[generate_surrogate_key.sql](generate_surrogate_key.sql) template supplies inline
orders and places `{{ macro() }}` in a `SELECT` statement. Python reads the
template as source text; the CLI receives its file path through `--template`.
Both forms produce a complete query that computes a surrogate key for each
inline order.

## Complete query with an automatic CTE wrapper

[deduplicate.py](deduplicate.py) and [deduplicate.sh](deduplicate.sh) call
`dbt_utils.deduplicate`. A `$cte` argument supplies three inline customer updates;
`partition_by="customer_id"` and `order_by="updated_at DESC"` generate SQL that
selects the latest update for each customer.

This macro returns a complete query, so no custom template is needed.
`dbt-run-macro` creates the input CTE, passes its generated identifier to the
macro, and wraps the result query in a final CTE and `SELECT`.

## Run the real-package smoke tests

```sh
uv run --locked python -m unittest discover -s tests/smoke -v
```

These checks are separate from the default offline suite in `tests`, which
uses local fixtures. The dedicated CI smoke job runs on Ubuntu with Python
3.12. It warms the pinned Hub dependency cache online with a dry run, then
renders both demos in Python and CLI form with native IPv4/IPv6 socket creation
blocked by the existing Linux test guard. The smoke tests check SQL output
without executing it against BigQuery.
