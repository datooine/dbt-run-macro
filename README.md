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

Write a complete SQL template and declare the package macros you want to use. Each
binding selects a macro by `name` and package source, with an optional local
`alias`. Call those aliases with ordinary Jinja positional or named arguments.
Values supplied through `context` are available under `data`.

These examples use the public package `dbt-labs/dbt_utils@1.4.1` with BigQuery.
They compile SQL without executing it or requiring warehouse credentials.
Initial dependency downloads may require network access.

### Generate surrogate keys inside a SELECT

`generate_surrogate_key` returns a SQL expression. The template supplies its
input rows and enclosing `SELECT`; macro arguments live directly in the call.
Save this as `generate_surrogate_key.sql`:

```sql
WITH orders AS (
    SELECT 1 AS customer_id, 101 AS order_id
    UNION ALL SELECT 1, 102
    UNION ALL SELECT 2, 201
)
SELECT
    customer_id,
    order_id,
    {{ surrogate_key(field_list=['customer_id', 'order_id']) }} AS surrogate_key
FROM orders
```

**Python SDK**

```python
from pathlib import Path
from dbt_run_macro import render

sql = render(
    Path("generate_surrogate_key.sql").read_text(encoding="utf-8"),
    [{
        "name": "generate_surrogate_key",
        "alias": "surrogate_key",
        "package": "dbt-labs/dbt_utils@1.4.1",
    }],
    "bigquery",
)
print(sql, end="")
```

`surrogate_key` is the template's callable alias. Its `field_list` contains SQL
column expressions. Python receives template **source text**.

**CLI**

Save the same binding list as `generate_surrogate_key.macros.json`:

```json
[
  {
    "name": "generate_surrogate_key",
    "alias": "surrogate_key",
    "package": "dbt-labs/dbt_utils@1.4.1"
  }
]
```

```sh
dbt-run-macro generate_surrogate_key.sql --adapter bigquery \
  --macros generate_surrogate_key.macros.json > surrogate_keys.sql
```

The CLI reads the SQL template and macro bindings from files. The generated SQL
contains the enclosing `SELECT` with the hash expression in `surrogate_key`.

### Deduplicate customer updates with a CTE input

`deduplicate` returns a complete query. The same template interface lets you
place that query after input CTE definitions. Save this as `deduplicate.sql`:

```sql
WITH {{ input_ctes() }}
{{ deduplicate(
    relation=data.updates,
    partition_by='customer_id',
    order_by='updated_at DESC'
) }}
```

**Python SDK**

```python
from pathlib import Path
from dbt_run_macro import render

sql = render(
    Path("deduplicate.sql").read_text(encoding="utf-8"),
    [{"name": "deduplicate", "package": "dbt-labs/dbt_utils@1.4.1"}],
    "bigquery",
    context={
        "updates": {
            "$cte": "SELECT 1 AS customer_id, 10 AS updated_at "
                    "UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30"
        }
    },
)
print(sql, end="")
```

Omitting `alias` makes the macro callable as `deduplicate`. The `$cte` descriptor
creates an input CTE and exposes its generated identifier string as
`data.updates`. It is not a native Relation. An ordinary string does not create
a CTE. `input_ctes()` emits the CTE definitions; the template supplies `WITH`
and the complete query. The tool does not add a query wrapper automatically.

**CLI**

Save the binding list as `deduplicate.macros.json`:

```json
[
  {"name": "deduplicate", "package": "dbt-labs/dbt_utils@1.4.1"}
]
```

Save the context object as `deduplicate.context.json`:

```json
{
  "updates": {
    "$cte": "SELECT 1 AS customer_id, 10 AS updated_at UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30"
  }
}
```

```sh
dbt-run-macro deduplicate.sql --adapter bigquery \
  --macros deduplicate.macros.json --context deduplicate.context.json \
  > deduplicated.sql
```

### Combine macros and repeat calls in one template

Bind several macros, then call them wherever the SQL needs them. For example:

```python
from dbt_run_macro import render

sql = render(
    """
    SELECT
        {{ surrogate_key(['customer_id', 'order_id']) }} AS order_key,
        {{ surrogate_key(['customer_id']) }} AS customer_key,
        {{ safe_divide(numerator='revenue', denominator='quantity') }} AS unit_revenue
    FROM raw.orders
    WHERE quantity >= {{ data.minimum_quantity }}
    """,
    [
        {
            "name": "generate_surrogate_key",
            "alias": "surrogate_key",
            "package": "dbt-labs/dbt_utils@1.4.1",
        },
        {"name": "safe_divide", "package": "dbt-labs/dbt_utils@1.4.1"},
    ],
    "bigquery",
    context={"minimum_quantity": 0},
)
print(sql, end="")
```

The repeated package source is resolved once. Each call receives its own
arguments; calls can use template variables, loops, filters, and conditionals.
The [runnable examples](examples/README.md) include all three demos with inline
data, Python SDK scripts, CLI shell scripts, SQL templates, and JSON files.

## Requirements

Requires Python 3.11+ and the full `dbt` v2 distribution (`>=2.0.20,<2.1`),
installed as a dependency. BigQuery is the supported adapter and is included
with `dbt`; a separate `dbt-bigquery` Python package is not required. The former
`dbt-run-macro[bigquery]` installation remains a compatibility alias. The command
is `dbt-run-macro`; the Python import is `dbt_run_macro`.

Use a clean virtual environment when migrating from dbt Core 1.x or `dbt-oss`.
Those distributions share namespace files with `dbt`; mixed engine
installations are unsupported and rejected.

This template API replaces the earlier `invoke` interface: move macro arguments
into calls in the template and supply variables through `context` under `data`.
The CLI now reads template, binding, and context files rather than a positional
macro/package pair and `--args`.

## CLI reference

```text
dbt-run-macro model.sql --adapter bigquery --macros macros.json
              [--context context.json] [--dry-run] [--no-cache] [--keep-project]
```

The SQL input is a template file. `--macros` reads a JSON array of bindings;
`--context` reads a JSON object and defaults to `{}`. JSON contents are supplied
through files, rather than inline command arguments. Relative input file paths
are resolved from the caller's working directory.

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
    macros: list[dict],
    adapter: str,
    *,
    context: dict | None = None,
) -> str: ...
```

`template` is source text, and the result is a plain `str`. Each binding has an
unqualified macro `name`, a `package` source, and an optional `alias` that defaults
to `name`. Aliases must be unique identifiers and cannot shadow reserved dbt or
tool names, naming hooks, or `default__`/adapter dispatch implementations.
All sources are resolved together, including transitive dependencies;
repeated sources are deduplicated. An empty binding list permits plain SQL/Jinja
templates.

Installed packages also expose their normal dbt namespaces, so qualified calls
such as `dbt_utils.safe_divide(...)` work alongside registered aliases.

`context` supplies JSON-compatible values under `data`, so a key named `limit`
is accessed as `data.limit`. Use bracket notation for arbitrary keys or names
matching dictionary methods, such as `data['some-key']` or `data['values']`.
Context does not replace dbt globals or imply SQL quoting. Invalid input raises `ValueError`;
dependency and compilation failures raise `RuntimeError`. Diagnostics go to stderr.

## Package sources

A binding's `package` accepts Hub shorthand or a native dependency object using
dbt's `packages.yml` fields:

| Source | `package` value |
| --- | --- |
| dbt Hub shorthand | `"dbt-labs/dbt_utils@1.4.1"` |
| dbt Hub object | `{"package":"dbt-labs/dbt_utils","version":"1.4.1"}` |
| Git, including repositories outside Hub | `{"git":"https://github.com/owner/repo.git","revision":"v1.0.0"}` |
| Git subdirectory | `{"git":"https://github.com/owner/repo.git","revision":"COMMIT_SHA","subdirectory":"dbt"}` |
| Local project | `{"local":"/path/to/dbt-package"}` |
| dbt tarball | `{"tarball":"https://example.org/package-1.0.0.tar.gz","name":"package_name"}` |

`owner/package@version` always means a Hub dependency; it does not guess whether
a GitHub repository exists. Hub versions and Git revisions are required. Prefer
exact versions or full commit SHAs. Git branches and moved tags remain frozen
in a cached snapshot until fresh resolution with `--no-cache`.

Git dependencies require Git on `PATH`; subdirectory sparse checkout requires
Git 2.26 or newer. The repository must contain `dbt_project.yml` at its root or
the specified subdirectory. Relative local paths are resolved from the caller's
working directory. The tool identifies the actual installed project namespace
from dependency metadata, so repository and Hub names need not match it.

Private Git repositories can use an explicit SSH Git URL, such as
`{"git":"git@github.com:owner/private-macros.git","revision":"COMMIT_SHA"}`.
Configure repository access and SSH authentication outside this tool; credentials
are needed for package installation, not warehouse access. See dbt's
[Git package and authentication documentation](https://docs.getdbt.com/docs/build/packages#ssh-key-method-cli-only).

Selected packages and their transitive dependencies must support dbt v2. Check
`require-dbt-version`, package documentation, and [dbt Hub compatibility
information](https://hub.getdbt.com/). Direct Git revisions must themselves be
compatible; do not assume Hub-specific compatibility downloads apply to them.

## Context, Relations, and CTEs

Context accepts strings, booleans, nulls, finite floats, arrays, and objects.
Integers must be between `-2**63` and `2**64 - 1`; values outside this range are
rejected to avoid native precision loss. Two singleton descriptor forms receive
special treatment recursively in the static context:

```json
{
  "table": {"$relation": "my-project.raw.events"},
  "updates": {"$cte": "SELECT 1 AS customer_id, 10 AS updated_at"}
}
```

`data.table` becomes a native BigQuery Relation without a warehouse request.
Accepted identifiers have three parts, optionally enclosed together in one pair
of backticks. Individually quoted parts, embedded dots, and whitespace are
rejected. Project names may contain hyphens; table decorators are supported.

`data.updates` becomes a generated CTE identifier string. The template must call
`input_ctes()` and place its definitions, `WITH`, commas, and query explicitly.
The helper emits comma-separated definitions without `WITH`, or an empty string
when no CTE inputs exist. It can also be called in a Jinja assignment. Multiple
inputs receive distinct deterministic names. No result CTE or enclosing `SELECT`
is added automatically.

Descriptors must have exactly one reserved key and a nonempty string value.
Define them in `context`, not as Jinja dictionaries constructed inside the SQL
template. CTE SQL and ordinary string values are data; embedded Jinja is not
re-evaluated. Macro arguments in the template follow normal dbt Jinja semantics.

## Offline behavior and limitations

Each call creates a disposable dbt project, installs or restores its dependency
tree, generates a model from the complete template, and compiles it in a separate
worker. The dummy BigQuery profile requires no warehouse credentials. Warehouse
introspection and SQL static analysis are disabled; SQL is not checked against
BigQuery and is never executed or materialized.

Package downloads can require network access. Cached dependencies or a fully
local dependency tree permit offline package resolution. Linux tests block native
IPv4/IPv6 socket creation and use a fresh dbt cache. Other platforms use Python
socket interception; that guard does not establish native offline behavior there.

Macros using `run_query`, catalog introspection, warehouse-dependent adapter
methods, or operational side effects are unsupported. A conservative check of
the model and reachable macro dependencies rejects known catalog access and
dynamic adapter method lookup, including in inactive branches. Calls to methods
with catalog names are also rejected on object receivers. SQL-generating package
macro functions with those names remain allowed. Unrelated package macros do
not block rendering. This compatibility check is not an execution sandbox;
templates and package code are trusted inputs.

## Cache and troubleshooting

- Dependency snapshots live in the platform user cache for `dbt-run-macro`.
  Set `DBT_RUN_MACRO_CACHE_DIR` to choose another directory.
- Cache identity includes the combined dependency declarations, dbt engine and
  adapter versions, and resolved lock state. Templates, aliases, context, and
  call arguments do not change the dependency cache identity.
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
full-template workflow.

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
[real-package smoke tests](tests/smoke/test_examples.py) warm the pinned Hub
package online with a dry run, then render the three shipped demos through both
Python and the actual CLI with native network access blocked on Linux. They
also fetch dbt-utils directly from public Git at commit
`49b932cb1f6fd0f7dfbf9048512db6415f570b20`, bypassing Hub downloads, then compile
with native network access blocked. They check compiled SQL and SDK/CLI
agreement without executing statements.

CI configures Python 3.11–3.13 on Linux, Python 3.12 on Windows/macOS, and a
separate Ubuntu/Python 3.12 example smoke job. The source distribution includes
examples and their SQL/JSON inputs, fixtures, tests, scripts, and Agent Skills
documentation. Distribution checks install wheel and source artifacts in clean
environments, run SDK/CLI calls outside the checkout, and verify that example
files are present in the source archive.

`scripts/benchmark.py` measures a fresh dependency cache and warm template
renders separately using a temporary local Git fixture. Each call starts a new
worker. The cache reuses dependencies, not an initialized engine or parsed
project. A warm call is not guaranteed to be faster; there is no performance
threshold. Remote package download latency is excluded by the local fixture.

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
