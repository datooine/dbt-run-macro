# Runnable SQL template examples

Each demo supplies a complete SQL template and a list of callable package
macros to `render`. All use the real public package
`dbt-labs/dbt_utils@1.4.1`, pinned to a v2-compatible release, with BigQuery.
Python calls the SDK; the shell scripts invoke the actual CLI with SQL and JSON
files. All input rows are inline.

The scripts compile SQL without executing it or requiring warehouse credentials.
SQL goes to stdout and diagnostics go to stderr. Resolving the pinned Hub
package initially may require network access; later invocations reuse its
cached dependency snapshot.

## Run the demos

From the repository root:

```sh
uv sync --locked

uv run --locked python examples/generate_surrogate_key.py > surrogate_keys.sql
uv run --locked sh examples/generate_surrogate_key.sh > surrogate_keys_cli.sql

uv run --locked python examples/deduplicate.py > deduplicated.sql
uv run --locked sh examples/deduplicate.sh > deduplicated_cli.sql

uv run --locked python examples/combined.py > combined.sql
uv run --locked sh examples/combined.sh > combined_cli.sql
```

Remove the redirections to display SQL in the terminal. With `dbt-run-macro`
installed in an activated environment, use Python or a shell directly:

```sh
python examples/combined.py
bash examples/combined.sh
```

Python scripts work across platforms. The shell scripts require POSIX `sh`,
Bash, or Git Bash on Windows. Every script locates sibling files relative to
itself and works from any caller working directory. Outside the repository
root, use full script paths and an environment with `dbt-run-macro` installed;
the `uv` commands above assume the repository root.

## Generate surrogate keys

[Python](generate_surrogate_key.py), [shell](generate_surrogate_key.sh),
[SQL template](generate_surrogate_key.sql),
[macro bindings](generate_surrogate_key.macros.json).

The binding selects `generate_surrogate_key` and exposes it as `surrogate_key`.
The template calls `surrogate_key(field_list=['customer_id', 'order_id'])` inside
its `SELECT`. That macro returns a SQL expression, so the template also supplies
inline orders, output columns, and the column alias.

Python passes the template's source text and a binding list to `render`. The CLI
reads the same template and bindings from `.sql` and `.json` files:

```sh
dbt-run-macro examples/generate_surrogate_key.sql --adapter bigquery \
  --macros examples/generate_surrogate_key.macros.json
```

## Deduplicate customer updates

[Python](deduplicate.py), [shell](deduplicate.sh), [SQL template](deduplicate.sql),
[macro bindings](deduplicate.macros.json), [context](deduplicate.context.json).

The binding's omitted `alias` defaults to `deduplicate`. A static `$cte`
descriptor in the context supplies three customer updates. The tool exposes its
generated identifier string as `data.updates`; this is not a native Relation.
The template explicitly emits `WITH {{ input_ctes() }}` before calling the
complete-query macro:

```sql
WITH {{ input_ctes() }}
{{ deduplicate(
    relation=data.updates,
    partition_by='customer_id',
    order_by='updated_at DESC'
) }}
```

There is no automatic result CTE or enclosing `SELECT`. The template determines
SQL placement and punctuation. Context JSON is passed separately from macro
bindings:

```sh
dbt-run-macro examples/deduplicate.sql --adapter bigquery \
  --macros examples/deduplicate.macros.json --context examples/deduplicate.context.json
```

## Combine macros and repeat calls

[Python](combined.py), [shell](combined.sh), [SQL template](combined.sql),
[macro bindings](combined.macros.json), [context](combined.context.json).

This template calls `surrogate_key` twice with different field lists and calls
`safe_divide(numerator='revenue', denominator='quantity')`. Both bindings share
the same package source, which is resolved once. `data.minimum_quantity` supplies
a JSON context value in the SQL predicate.

```sh
dbt-run-macro examples/combined.sql --adapter bigquery \
  --macros examples/combined.macros.json --context examples/combined.context.json
```

## Run the real-package smoke tests

```sh
uv run --locked python -m unittest discover -s tests/smoke -v
```

The [smoke suite](../tests/smoke/test_examples.py) is separate from the default
local-fixture suite. Its Ubuntu/Python 3.12 CI job warms the pinned Hub package
online with a dry run, then renders all three demos through Python and the CLI
from outside the checkout with native IPv4/IPv6 socket creation blocked by the
Linux test guard. It checks generated SQL, repeated calls, context values,
explicit CTE composition, and agreement between SDK and CLI output. It does not
execute SQL against BigQuery. A separate case fetches dbt-utils directly from
public Git at commit `49b932cb1f6fd0f7dfbf9048512db6415f570b20` (the 1.4.1 tag),
then compiles from that cached source with native networking blocked. This
checks the Git source path independently of Hub's compatibility downloads.
