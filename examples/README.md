# Runnable SQL template examples

Each demo passes a complete SQL template and package list to `render`. Python
calls the SDK; shell scripts invoke the actual CLI with inline `--packages`
arguments. All input rows are inline. The scripts default to BigQuery; the
surrogate-key and combined SQL templates can also be rendered for Snowflake
and DuckDB as shown below. The sessionization package supports BigQuery only.

The first three demos use `dbt-labs/dbt_utils@1.4.1` from dbt Hub. The fourth
uses [dbt-event-patterns at Git tag `0.1.0`](https://github.com/datooine/dbt-event-patterns/tree/0.1.0)
directly, without a Hub dependency. Both forms call macros through their native
package namespaces.

The scripts compile SQL without executing it or requiring warehouse credentials.
SQL goes to stdout and diagnostics go to stderr. Resolving the package initially
may require network access. Variables also participate in dependency resolution,
so changing their values or CLI representation can select a new cache snapshot.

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

uv run --locked python examples/sessionize_events.py > sessionized.sql
uv run --locked sh examples/sessionize_events.sh > sessionized_cli.sql
```

Remove redirections to display SQL in the terminal. With `dbt-run-macro`
installed in an activated environment, use Python or a shell directly:

```sh
python examples/combined.py
bash examples/combined.sh
```

Python scripts work across platforms. Shell scripts require POSIX `sh`, Bash,
or Git Bash on Windows. Scripts locate sibling files relative to themselves
and work from any caller working directory. Outside the repository root, use
full script paths and an environment with `dbt-run-macro` installed; the `uv`
commands above assume the repository root.

## Generate surrogate keys

[Python](generate_surrogate_key.py), [shell](generate_surrogate_key.sh),
[SQL template](generate_surrogate_key.sql).

The template calls
`dbt_utils.generate_surrogate_key(field_list=['customer_id', 'order_id'])`
inside a `SELECT`. That macro returns a SQL expression, so the template also
supplies inline orders, output columns, and the column name.

Python passes the template's source text and package list to `render`. The CLI
reads the template file and takes package references inline:

```sh
dbt-run-macro examples/generate_surrogate_key.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1
```

## Deduplicate customer updates

[Python](deduplicate.py), [shell](deduplicate.sh), [SQL template](deduplicate.sql).

An ordinary `updates` CTE supplies three customer updates. The template places
the complete query returned by `dbt_utils.deduplicate` in a `result` CTE:

```sql
WITH updates AS (
    SELECT 1 AS customer_id, 10 AS updated_at
    UNION ALL SELECT 1, 20
    UNION ALL SELECT 2, 30
),
result AS (
    {{ dbt_utils.deduplicate(
        relation='updates',
        partition_by='customer_id',
        order_by='updated_at DESC'
    ) }}
)
SELECT * FROM result
```

The string `'updates'` names the SQL CTE. All query composition is visible in
the template:

```sh
dbt-run-macro examples/deduplicate.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1
```

## Combine macros and pass dbt variables

[Python](combined.py), [shell](combined.sh), [SQL template](combined.sql).

This template calls `dbt_utils.generate_surrogate_key` twice with different
field lists and calls `dbt_utils.safe_divide`. Its predicate uses
`var('minimum_quantity', 1)`. The SDK passes `vars={"minimum_quantity": 0}`;
the CLI passes the same value using native dbt syntax:

```sh
dbt-run-macro examples/combined.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1 --vars '{"minimum_quantity": 0}'
```

`--vars` takes an inline YAML mapping; JSON mappings also work. Omitting the
value uses the template's default of `1`. A missing required `var('name')`
without a default produces dbt's compilation error. Variables are passed to
both dependency resolution and compilation, including package-internal
`var()` calls. There is no separate Python/Jinja rendering pass.

## Sessionize events using a Git package

[Python](sessionize_events.py), [shell](sessionize_events.sh),
[SQL template](sessionize_events.sql).

The template supplies five events in an ordinary `events` CTE and places the
query returned by `dbt_event_patterns.sessionize_events` in a `sessionized` CTE.
Its inactivity threshold comes from `var('inactivity_seconds', 300)`.

The SDK lists
`"git+https://github.com/datooine/dbt-event-patterns.git@0.1.0"` in `packages`
and passes `vars={"inactivity_seconds": 300}`. The CLI uses the same Git tag and
variable directly:

```sh
dbt-run-macro examples/sessionize_events.sql --adapter bigquery \
  --packages git+https://github.com/datooine/dbt-event-patterns.git@0.1.0 \
  --vars '{"inactivity_seconds": 300}'
```

The first three events form one session and the last two form another. A gap
exactly equal to the threshold stays in the existing session; a larger gap
starts another. The macro preserves input columns and adds session ID,
timestamps, counts, and event positions. Its optional warehouse-backed column
collision check remains disabled. Input column names must avoid the output
names and the package's reserved `__dep_` prefix.

Git packages require Git on `PATH`. Use an explicit tag or full commit SHA.
Shortened commit hashes are not expanded.
For source options such as `subdirectory`, use a native dictionary in the SDK
or quote the equivalent JSON object as a single `--packages` argument.

## Render the same template for other adapters

Reuse the surrogate-key or combined template with `snowflake` or `duckdb`:

```python
from pathlib import Path
from dbt_run_macro import render

template = Path("examples/generate_surrogate_key.sql").read_text(encoding="utf-8")
snowflake_sql = render(template, ["dbt-labs/dbt_utils@1.4.1"], "snowflake")
duckdb_sql = render(template, ["dbt-labs/dbt_utils@1.4.1"], "duckdb")
```

```sh
dbt-run-macro examples/generate_surrogate_key.sql --adapter snowflake \
  --packages dbt-labs/dbt_utils@1.4.1
dbt-run-macro examples/generate_surrogate_key.sql --adapter duckdb \
  --packages dbt-labs/dbt_utils@1.4.1
```

The adapter selects native macro dispatch, generated types, identifier quoting,
Relations, and `target.type`. Handwritten SQL is not translated. These two
templates use portable input SQL, so no adapter-specific copy is needed.
The event-sessionization macro remains BigQuery-only. All adapters use dummy
offline profiles; no adapter extras or warehouse credentials are needed.

## Run the real-package smoke tests

```sh
uv run --locked python -m unittest discover -s tests/smoke -v
```

The [smoke suite](../tests/smoke/test_examples.py) is separate from the default
local-fixture suite. Its Ubuntu/Python 3.12 CI job warms Hub and Git dependency
snapshots online using each demo's variables, then renders all four through
Python and the CLI from outside the checkout with native IPv4/IPv6 socket
creation blocked by the Linux test guard. It checks generated SQL, repeated
calls, native variables, ordinary CTE composition, and SDK/CLI agreement.
The same suite also renders the surrogate-key and combined templates for
Snowflake and DuckDB through both the SDK and CLI, checking native hash/type
SQL and matching output.

A separate case fetches dbt-utils directly from public Git at commit
`49b932cb1f6fd0f7dfbf9048512db6415f570b20` (the 1.4.1 tag), then compiles from
that cached source with networking blocked and the package-internal
`surrogate_key_treat_nulls_as_empty_strings` variable enabled. No smoke test
executes SQL against a database.
