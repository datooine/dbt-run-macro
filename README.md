# dbt-run-macro

**Put dbt's macro ecosystem to work in your application.**

dbt packages offer a wealth of reusable SQL logic, from simple expressions to complex transformations. Yet leveraging even a single macro typically requires setting up and configuring an entire dbt project.

`dbt-run-macro` puts SQL-generating package macros one Python call or CLI command
away. Choose packages, call their macros inside a SQL template, and get SQL
back without maintaining a dbt project or configuring warehouse credentials.

It's a building block for embedding dbt into SaaS products: reuse dbt's macro
ecosystem in your APIs, application features, and data workflows, while your
application controls when and where the SQL runs.

```sh
python -m pip install dbt-run-macro
```

## How it works

Write a complete SQL template and list its package dependencies. Call macros by
their native dbt package-qualified names, such as
`dbt_utils.generate_surrogate_key(...)`. dbt renders the supplied SQL/Jinja;
there is no separate Python/Jinja rendering pass.

The first examples use the public package `dbt-labs/dbt_utils@1.4.1` with
BigQuery. Later examples cover Git packages, Snowflake, and DuckDB. They compile
SQL without executing it or requiring warehouse credentials. Initial package
downloads may require network access.

### Generate surrogate keys inside a SELECT

`generate_surrogate_key` returns a SQL expression. The template supplies its
input rows and enclosing `SELECT`. Save this as `generate_surrogate_key.sql`:

```sql
WITH orders AS (
    SELECT 1 AS customer_id, 101 AS order_id
    UNION ALL SELECT 1, 102
    UNION ALL SELECT 2, 201
)
SELECT
    customer_id,
    order_id,
    {{ dbt_utils.generate_surrogate_key(field_list=['customer_id', 'order_id']) }} AS surrogate_key
FROM orders
```

**Python SDK**

```python
from pathlib import Path
from dbt_run_macro import render

sql = render(
    Path("generate_surrogate_key.sql").read_text(encoding="utf-8"),
    ["dbt-labs/dbt_utils@1.4.1"],
    "bigquery",
)
print(sql, end="")
```

Python receives template **source text**. The macro's `field_list` argument
contains SQL column expressions directly in the template.

**CLI**

```sh
dbt-run-macro generate_surrogate_key.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1 > surrogate_keys.sql
```

The CLI reads the SQL template from a file and takes package references inline.
The generated SQL contains the enclosing `SELECT` with the hash expression in
`surrogate_key`.

### Deduplicate customer updates with ordinary SQL CTEs

`deduplicate` returns a complete query. Give it an ordinary SQL CTE name and
place the result in another CTE. Save this as `deduplicate.sql`:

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

**Python SDK**

```python
from pathlib import Path
from dbt_run_macro import render

sql = render(
    Path("deduplicate.sql").read_text(encoding="utf-8"),
    ["dbt-labs/dbt_utils@1.4.1"],
    "bigquery",
)
print(sql, end="")
```

**CLI**

```sh
dbt-run-macro deduplicate.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1 > deduplicated.sql
```

`relation='updates'` passes the CTE name to the macro as a string. The template
owns its input SQL, `WITH`, commas, result CTE, and final `SELECT`.

### Combine macros and pass native dbt variables

A package can provide several macros, and a template can call each more than
once. Use native `var()` calls when values come from the application:

```python
from dbt_run_macro import render

sql = render(
    """
    SELECT
        {{ dbt_utils.generate_surrogate_key(['customer_id', 'order_id']) }} AS order_key,
        {{ dbt_utils.generate_surrogate_key(['customer_id']) }} AS customer_key,
        {{ dbt_utils.safe_divide(numerator='revenue', denominator='quantity') }} AS unit_revenue
    FROM raw.orders
    WHERE quantity >= {{ var('minimum_quantity', 1) }}
    """,
    ["dbt-labs/dbt_utils@1.4.1"],
    "bigquery",
    vars={"minimum_quantity": 0},
)
print(sql, end="")
```

The [combined template](examples/combined.sql) includes inline orders so it can
also be run through the CLI:

```sh
dbt-run-macro examples/combined.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1 --vars '{minimum_quantity: 0}' > combined.sql
```

`--vars` takes an inline YAML mapping using dbt's syntax; JSON mappings such as
`--vars '{"minimum_quantity": 0}'` also work. The
[runnable examples](examples/README.md) include these demos as Python and
shell scripts.

### Sessionize events with a Git package outside Hub

Packages do not have to come from dbt Hub. This example uses
[`datooine/dbt-event-patterns` at tag `0.1.0`](https://github.com/datooine/dbt-event-patterns/tree/0.1.0)
and calls its native `dbt_event_patterns.sessionize_events` macro. Save this as
`sessionize_events.sql`:

```sql
WITH events AS (
    SELECT 'a' AS event_id, 'user_1' AS user_id, TIMESTAMP('2026-01-01 10:00:00+00') AS event_at
    UNION ALL SELECT 'b', 'user_1', TIMESTAMP('2026-01-01 10:03:00+00')
    UNION ALL SELECT 'c', 'user_1', TIMESTAMP('2026-01-01 10:08:00+00')
    UNION ALL SELECT 'd', 'user_1', TIMESTAMP('2026-01-01 10:14:00+00')
    UNION ALL SELECT 'e', 'user_1', TIMESTAMP('2026-01-01 10:16:00+00')
),
sessionized AS (
    {{ dbt_event_patterns.sessionize_events(
        relation='events',
        event_ts='event_at',
        partition_by=['user_id'],
        inactivity_seconds=var('inactivity_seconds', 300),
        tie_breaker=['event_id']
    ) }}
)
SELECT * FROM sessionized
ORDER BY user_id, event_at, event_id
```

**Python SDK**

```python
from pathlib import Path
from dbt_run_macro import render

sql = render(
    Path("sessionize_events.sql").read_text(encoding="utf-8"),
    ["git+https://github.com/datooine/dbt-event-patterns.git@0.1.0"],
    "bigquery",
    vars={"inactivity_seconds": 300},
)
print(sql, end="")
```

**CLI**

```sh
dbt-run-macro sessionize_events.sql --adapter bigquery \
  --packages git+https://github.com/datooine/dbt-event-patterns.git@0.1.0 \
  --vars '{"inactivity_seconds": 300}' > sessionized.sql
```

The macro adds session IDs, start/end timestamps, counts, and event positions.
With a five-minute threshold, the first three events form one session and the
last two form another; an exact five-minute gap stays in the same session.
Its optional warehouse-backed column-collision validation remains disabled.
The [runnable sessionization demo](examples/sessionize_events.sql) selects the
output columns explicitly. These commands compile SQL without executing it.
This package's sessionization macro supports BigQuery only.

### Render for Snowflake or DuckDB

Select `snowflake` or `duckdb` to use that adapter's native macro dispatch,
types, and identifier quoting. The surrogate-key and combined templates use
portable input SQL, so the same files can be rendered for either adapter:

```python
from pathlib import Path
from dbt_run_macro import render

template = Path("examples/generate_surrogate_key.sql").read_text(encoding="utf-8")
snowflake_sql = render(template, ["dbt-labs/dbt_utils@1.4.1"], "snowflake")
duckdb_sql = render(template, ["dbt-labs/dbt_utils@1.4.1"], "duckdb")
```

```sh
dbt-run-macro examples/generate_surrogate_key.sql --adapter snowflake \
  --packages dbt-labs/dbt_utils@1.4.1 > surrogate_keys_snowflake.sql
dbt-run-macro examples/generate_surrogate_key.sql --adapter duckdb \
  --packages dbt-labs/dbt_utils@1.4.1 > surrogate_keys_duckdb.sql
```

The selected adapter compiles macros; it does not translate handwritten SQL.
Use packages and template SQL that support your target adapter.

## Requirements

Requires Python 3.11+ and the full `dbt` v2 distribution (`>=2.0.20,<2.1`),
installed as a dependency. Supported adapters are `bigquery`, `snowflake`, and
`duckdb`; their implementations are included with `dbt`. No adapter extras,
separate adapter Python packages, or warehouse credentials are required.
Install `dbt-run-macro`. The command is `dbt-run-macro`; the Python import is
`dbt_run_macro`.

Use a clean virtual environment when migrating from dbt Core 1.x or `dbt-oss`.
Those distributions share namespace files with `dbt`; mixed engine
installations are unsupported and rejected.

This template API replaces `invoke(...)` and positional macro CLI calls. Move
macro calls and arguments into SQL, list their packages separately, and use
native `var()` for application parameters.

## CLI reference

```text
dbt-run-macro model.sql --adapter {bigquery,snowflake,duckdb}
              [--packages PACKAGE [PACKAGE ...]]
              [--vars 'YAML mapping'] [--dry-run] [--no-cache] [--keep-project]
```

The SQL input is a template file. `--packages` takes one or more inline Hub
references, `git+URL@revision` references, or quoted native JSON dependency
objects. Repeat the flag to add more entries, or omit it for plain SQL/Jinja.
`--vars` accepts an inline YAML mapping, including JSON, and defaults to an
empty mapping. Relative template and local dependency paths resolve from the
caller's working directory.
`--adapter` is required and accepts `bigquery`, `snowflake`, or `duckdb`.

```sh
dbt-run-macro model.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1 \
             git+https://github.com/datooine/dbt-event-patterns.git@0.1.0
```

Successful stdout contains only compiled SQL and a trailing newline. dbt logs,
macro `log()`/`print()` output, errors, and retained project paths go to stderr.
Failures never emit partial SQL. Exit codes are `0` for success, `1` for
dependency or compilation failure, and `2` for invalid input or configuration.
Help and `--version` print to stdout. Redirect stdout to save SQL; the CLI does
not execute generated statements.

## Python reference

```python
from dbt_run_macro import render

def render(
    template: str,
    packages: list[str | dict],
    adapter: str,
    *,
    vars: dict | None = None,
) -> str: ...
```

`template` is source text, and the result is a plain `str`. Package sources are
resolved together, including transitive dependencies; repeated sources are
deduplicated. An empty package list permits plain SQL/Jinja templates.

`vars` supplies native dbt variables. Use JSON-compatible values in the SDK
mapping; integers must be between `-2**63` and `2**64 - 1`, and floats must be
finite. Invalid input raises `ValueError`; dependency and compilation failures
raise `RuntimeError`. Diagnostics go to stderr.

### Native dbt variables

Variables are passed through dbt's native `--vars` mechanism during dependency
resolution and compilation. They are available to `var()` calls in the supplied
template and inside packages, including transitive dependency declarations.
For example, dbt-utils' behavior flag can be passed as
`vars={"surrogate_key_treat_nulls_as_empty_strings": True}` or
`--vars '{surrogate_key_treat_nulls_as_empty_strings: true}'`.

`var('name', default)` uses its default when no value is supplied. A missing
required `var('name')` produces the underlying dbt compilation error. Variables
do not become arbitrary top-level Jinja globals or imply SQL quoting; the SQL
template and package macros control how values are used.

## Package sources

Each package entry accepts Hub shorthand, Git shorthand, or a native dependency
object using dbt's `packages.yml` fields. The SDK takes a list; each CLI entry
is an inline argument, with native JSON objects quoted as one argument:

| Source | Package entry |
| --- | --- |
| dbt Hub shorthand | `"dbt-labs/dbt_utils@1.4.1"` |
| dbt Hub object | `{"package":"dbt-labs/dbt_utils","version":"1.4.1"}` |
| Git shorthand | `"git+https://github.com/datooine/dbt-event-patterns.git@0.1.0"` |
| Git, including repositories outside Hub | `{"git":"https://github.com/owner/repo.git","revision":"v1.0.0"}` |
| Git subdirectory | `{"git":"https://github.com/owner/repo.git","revision":"COMMIT_SHA","subdirectory":"dbt"}` |
| Local project | `{"local":"/path/to/dbt-package"}` |
| dbt tarball | `{"tarball":"https://example.org/package-1.0.0.tar.gz","name":"package_name"}` |

`owner/package@version` always means a Hub dependency; it does not guess whether
a GitHub repository exists. Hub versions and Git revisions are required. Prefer
exact Hub versions and explicit Git tags or full commit SHAs. Shortened commit
hashes are not expanded. Git branches and moved tags remain frozen
in a cached snapshot until fresh resolution with `--no-cache`.

Use a native JSON object for options such as a Git subdirectory:

```sh
dbt-run-macro model.sql --adapter bigquery \
  --packages '{"git":"https://github.com/owner/repo.git","revision":"v1.0.0","subdirectory":"dbt"}'
```

Git dependencies require Git on `PATH`; subdirectory sparse checkout requires
Git 2.26 or newer. The repository must contain `dbt_project.yml` at its root or
the specified subdirectory. Native calls use that project's actual namespace,
which may differ from its repository or Hub name. For example,
`dbt-labs/dbt_utils` exposes macros through `dbt_utils`.

Private Git repositories can use an explicit SSH Git URL, such as
`{"git":"git@github.com:owner/private-macros.git","revision":"COMMIT_SHA"}`.
Configure repository access and SSH authentication outside this tool; credentials
are needed for package installation, not warehouse access. See dbt's
[Git package and authentication documentation](https://docs.getdbt.com/docs/build/packages#ssh-key-method-cli-only).

Selected packages and their transitive dependencies must support dbt v2. Check
`require-dbt-version`, package documentation, and [dbt Hub compatibility
information](https://hub.getdbt.com/). Direct Git revisions must themselves be
compatible; do not assume Hub-specific compatibility downloads apply to them.

## SQL composition and native Relations

The supplied SQL/Jinja becomes the dbt model unchanged. Use ordinary CTEs,
subqueries, local Jinja variables, loops, and package-qualified macro calls.
There is no preprocessing of the SQL template or automatic query wrapping.

`--adapter` selects dbt's compilation context: dispatched macro implementations,
identifier quoting, native Relations, and `target.type`. Handwritten SQL remains
as supplied; dbt does not translate it into another warehouse's SQL dialect.
Writing Snowflake SQL in the template does not switch the adapter; select
`snowflake` explicitly. Packages and their dispatched macros must support the
chosen adapter. The shipped event-sessionization package supports BigQuery only.

A macro accepting a relation-like identifier can receive a string such as
`'updates'`. If a macro requires a native Relation and its properties, construct
one directly in Jinja:

```sql
{% set events = api.Relation.create(
    database='my-project', schema='raw', identifier='events'
) %}
SELECT * FROM {{ events }}
```

Constructing this object does not query the warehouse or provide catalog
metadata. Whether the macro expects an identifier string or a Relation follows
its native dbt interface.

## Offline behavior and limitations

Each call creates a disposable dbt project, installs or restores its dependency
tree, writes the supplied template as a model, and compiles it in a separate
worker. Each adapter receives a dummy offline profile; DuckDB's profile
deliberately prevents opening a database. No caller warehouse profile or
credentials are required. Warehouse introspection and SQL static analysis are
disabled; SQL is not checked against
the target database and is never executed or materialized.

Package downloads can require network access. Cached dependencies or a fully
local dependency tree permit offline package resolution. Linux tests block native
IPv4/IPv6 socket creation and use a fresh dbt cache. Other platforms use Python
socket interception; that guard does not establish native offline behavior there.

Macros using `run_query`, catalog introspection, warehouse-dependent adapter
methods, or operational side effects are unsupported. A conservative check of
the model and reachable macro dependencies rejects known catalog access and
dynamic adapter method lookup. A catalog branch proven inactive from literal
arguments or simple static predicates can pass. Conditions requiring native
`var()` evaluation remain unknown and are checked conservatively.
Calls to methods with catalog names are also rejected on object receivers.
SQL-generating package
macro functions with those names remain allowed. Unrelated package macros do
not block rendering. This compatibility check is not an execution sandbox;
templates and package code are trusted inputs.

## Cache and troubleshooting

- Dependency snapshots live in the platform user cache for `dbt-run-macro`.
  Set `DBT_RUN_MACRO_CACHE_DIR` to choose another directory.
- Cache identity includes combined dependency declarations, dbt engine and adapter
  versions, variables, and resolved lock state. Changing variables selects a
  different dependency snapshot because dependencies can use native `var()`.
  Templates do not change dependency cache identity. The CLI preserves variable
  YAML text, so equivalent YAML/JSON representations can use separate snapshots.
- Process locks and atomic publication protect concurrent calls. Models,
  profiles, and compiled artifacts are specific to each invocation.
- Local dependencies, including transitive local dependencies, bypass persistent
  caching. Invalid cache records are rebuilt.
- `--no-cache` bypasses reads and writes and resolves fresh dependencies.
- `--dry-run` resolves dependencies and prints generated files to stderr without
  compiling or verifying macro existence. It may download packages.
- `--keep-project` retains and reports the workspace on success or failure.

For macro failures, inspect argument names, SQL shape, and warehouse requirements.
The bundled [assistant skill](skills/dbt-run-macro/SKILL.md) describes the same
native SQL/Jinja workflow.

## Development and validation

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked python -m unittest discover -s tests -v
uv run --locked python -m unittest discover -s tests/smoke -v
uv build --no-sources
uv run --locked python scripts/smoke_distribution.py --distribution-dir dist
uv run --locked python scripts/benchmark.py
```

The default test suite uses local fixtures. The separate
[real-package smoke tests](tests/smoke/test_examples.py) warm pinned packages
online with dry runs, then render four shipped demos through Python and the
actual CLI with native network access blocked on Linux. The sessionization
demo fetches dbt-event-patterns directly from Git at tag `0.1.0`. They also fetch
dbt-utils directly from public Git at commit
`49b932cb1f6fd0f7dfbf9048512db6415f570b20`, bypassing Hub downloads, then compile
with native networking blocked and a package-internal dbt variable enabled.
They check compiled SQL and SDK/CLI agreement without executing statements.
Additional real-package cases render the same surrogate-key and combined
templates for Snowflake and DuckDB through both the SDK and CLI.

CI configures Python 3.11–3.13 on Linux, Python 3.12 on Windows/macOS, and a
separate Ubuntu/Python 3.12 example smoke job. The source distribution includes
examples and their SQL templates, fixtures, tests, scripts, and Agent
Skills documentation. Distribution checks install wheel and source artifacts in
clean environments, run SDK/CLI calls outside the checkout, and verify that
example files are present in the source archive. Installed SDK/CLI checks cover
all three supported adapters.

`scripts/benchmark.py` measures a fresh dependency cache and warm template
renders separately using a temporary local Git fixture. Each call starts a new
worker. The cache reuses dependencies, not an initialized engine or parsed
project. A warm call is not guaranteed to be faster; there is no performance
threshold. Remote package download latency is excluded by the local fixture.
Use `--macro package_namespace.macro_name` for another no-argument macro.

## Publishing releases

Publishing follows `gitvars-render`'s conventions. The PyPI and TestPyPI project
is `dbt-run-macro`, hosted at `datooine/dbt-run-macro` on GitHub. `pyproject.toml`
is the single version source; `dbt-run-macro --version` reads the installed
`dbt-run-macro` distribution metadata.

| Event after successful CI | Result |
| --- | --- |
| Pull request | Tests/builds; no publishing |
| Push to `main` before any release tag | Development build to TestPyPI |
| Push with unchanged released version | Next-patch development build to TestPyPI |
| Version above the latest release tag | Tag the tested commit and publish to PyPI |
| Push of a matching version tag | Verify version/tag/tests and publish to PyPI |

The first production release is explicit:

```sh
git tag v0.1.0
git push origin v0.1.0
```

For subsequent releases, run `uv version 0.1.1`, commit `pyproject.toml` and
`uv.lock`, and merge to `main`. Stable releases use canonical `MAJOR.MINOR.PATCH`
versions. Development builds use a unique `.dev` serial derived from the workflow
run and attempt; that version change stays in the build checkout.

The workflow serializes publication, rejects version regressions and mismatched
tags, never moves an existing tag, and tags the exact commit CI tested. Retrying
a tagged release skips distributions already uploaded. Wheel and source
installations are checked before upload.

Configure trusted publishers on PyPI and TestPyPI and create GitHub environments:

| Setting | PyPI | TestPyPI |
| --- | --- | --- |
| Project | `dbt-run-macro` | `dbt-run-macro` |
| Repository owner | `datooine` | `datooine` |
| Repository name | `dbt-run-macro` | `dbt-run-macro` |
| Workflow | `publish.yml` | `publish.yml` |
| Environment | `pypi` | `testpypi` |

Uploads use OIDC trusted publishing, without a stored registry API token. Pending
publishers can create the project on its first upload; see the
[PyPI trusted-publishing documentation](https://docs.pypi.org/trusted-publishers/).
