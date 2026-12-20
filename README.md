# dbt-run-macro

**Put dbt's macro ecosystem to work in your application.**

dbt packages are full of useful SQL logic, from surrogate keys to reusable
expressions. Reusing a single macro usually means creating and configuring a
dbt project first.

`dbt-run-macro` puts SQL-generating package macros one Python call or CLI command
away. Choose a package, pass arguments, and get SQL back, without maintaining a
dbt project or configuring warehouse credentials.

It's a building block for embedding dbt into SaaS products: reuse dbt's macro
ecosystem in your APIs, application features, and data workflows, while your
application controls when and where the SQL runs.

```sh
python -m pip install dbt-run-macro
```

## How it works

Choose a macro, its package, and an adapter; pass the macro's named arguments;
get back rendered SQL. In Python, `args` is a dictionary. On the command line,
`--args` is the same mapping encoded as JSON.

These two examples use `dbt-labs/dbt_utils@1.4.1` with BigQuery and inline data.
They illustrate how to compose a macro that returns an expression and one that
returns a complete query.

### 1. Generate surrogate keys: place an expression in a SELECT

`generate_surrogate_key` accepts a `field_list` of SQL column expressions and
returns a hash expression. To make that expression part of a complete query,
provide a template that supplies the input rows, output columns, and alias.
`{{ macro() }}` marks where to invoke the selected macro with your arguments.

Save this template as `generate_surrogate_key.sql`:

```sql
WITH orders AS (
    SELECT 1 AS customer_id, 101 AS order_id
    UNION ALL SELECT 1, 102
    UNION ALL SELECT 2, 201
)
SELECT
    customer_id,
    order_id,
    {{ macro() }} AS surrogate_key
FROM orders
```

**Python SDK**

```python
from pathlib import Path
from dbt_run_macro import invoke

sql = invoke(
    "generate_surrogate_key",
    "dbt-labs/dbt_utils@1.4.1",
    "bigquery",
    args={"field_list": ["customer_id", "order_id"]},
    template=Path("generate_surrogate_key.sql").read_text(encoding="utf-8"),
)
print(sql, end="")
```

The first three arguments select the macro, the dbt Hub package and version,
and the adapter. `field_list` is a named argument to the macro itself. Python's
`template` parameter takes the template's **source text**, which this example
reads from the file.

**CLI / shell script**

```sh
dbt-run-macro generate_surrogate_key dbt-labs/dbt_utils@1.4.1 bigquery \
  --args '{"field_list":["customer_id","order_id"]}' \
  --template generate_surrogate_key.sql > surrogate_keys.sql
```

The CLI passes the same named arguments through `--args`. Its `--template`
option takes a **file path**. The resulting SQL contains the enclosing `SELECT`
with the macro's expression in the `surrogate_key` column.

### 2. Deduplicate customer updates: pass a query as CTE input

`deduplicate` returns a complete query. Give it rows through a `$cte` descriptor
and specify how to group and order them. Here, the generated query keeps the
latest update for each customer.

**Python SDK**

```python
from dbt_run_macro import invoke

input_sql = (
    "SELECT 1 AS customer_id, 10 AS updated_at "
    "UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30"
)

sql = invoke(
    "deduplicate",
    "dbt-labs/dbt_utils@1.4.1",
    "bigquery",
    args={
        "relation": {"$cte": input_sql},
        "partition_by": "customer_id",
        "order_by": "updated_at DESC",
    },
)
print(sql, end="")
```

`relation`, `partition_by`, and `order_by` are the macro's named arguments.
`{"$cte": input_sql}` tells `dbt-run-macro` to create an input CTE and pass its
generated identifier string as `relation`. The partition and order expressions
are passed through to the macro as strings.

Because this macro already returns a complete `SELECT`, no template is needed.
The tool adds the input CTE and wraps the macro's result in a final query
automatically.

**CLI / shell script**

```sh
dbt-run-macro deduplicate dbt-labs/dbt_utils@1.4.1 bigquery \
  --args '{
    "relation": {
      "$cte": "SELECT 1 AS customer_id, 10 AS updated_at UNION ALL SELECT 1, 20 UNION ALL SELECT 2, 30"
    },
    "partition_by": "customer_id",
    "order_by": "updated_at DESC"
  }' > deduplicated.sql
```

Single quotes around the JSON keep the shell from expanding `$cte`.
Both examples render SQL without executing it or requiring warehouse
credentials; resolving the package for the first time may require network access.
Runnable Python and shell versions are in [examples](examples/README.md).

## Requirements

Requires Python 3.11+ and the full `dbt` v2 distribution (`>=2.0.20,<2.1`),
installed as a dependency. This tool uses only the v2 engine; dbt Core 1.x and
`dbt-oss` are not supported. BigQuery is the supported adapter, included with
`dbt`; a separate `dbt-bigquery` Python package is not required. The former
`dbt-run-macro[bigquery]` installation remains valid as a compatibility alias.
The PyPI distribution is `dbt-run-macro`. It installs the `dbt-run-macro` command;
the Python import is `dbt_run_macro`.

Use a clean virtual environment when migrating from dbt Core 1.x or `dbt-oss`.
Those distributions share Python namespace files with `dbt`; installing multiple
engines into one environment is unsupported and rejected by the tool. Install
`dbt-run-macro` in a newly created environment instead of upgrading over an
existing engine installation.

## Use the CLI

```text
dbt-run-macro <macro> <package> <adapter> [--args JSON] [--template PATH]
           [--dry-run] [--no-cache] [--keep-project]
```

Successful stdout contains only compiled SQL and a trailing newline. dbt logs,
macro `log()`/`print()` output, errors, and retained project paths go to stderr.
Failures never emit partial SQL. Exit codes are `0` for success, `1` for dependency
or compilation failure, and `2` for invalid input or configuration. Help and
`--version` are informational commands and print to stdout.

There is no execution command, `run-operation`, output-file option, or positional
macro argument support. Redirect SQL with your shell.

## Use Python

The public function returns a plain `str`:

```python
def invoke(
    macro: str,
    package: str,
    adapter: str,
    *,
    args: dict | None = None,
    template: str | None = None,
) -> str: ...
```

Python `template` is **source text**. CLI `--template` is a **file path**. Omitted
arguments become an empty named-argument object, allowing macro defaults.
Invalid inputs raise `ValueError`; dependency and compilation failures raise
`RuntimeError`. Diagnostics are written to stderr, including from Python.

## Package sources

Dependency resolution and installation use `dbt deps`, including transitive
dependencies and dbt's lock file. Supply one standard dependency entry as a JSON
string, using the same fields as `packages.yml`:

| Source | Package argument |
| --- | --- |
| dbt Hub | `'{"package":"dbt-labs/dbt_utils","version":"1.4.1"}'` |
| Git | `'{"git":"https://github.com/owner/repo.git","revision":"v1.0.0"}'` |
| Git subdirectory | `'{"git":"https://github.com/owner/repo.git","revision":"COMMIT_SHA","subdirectory":"dbt"}'` |
| Local project | `'{"local":"/path/to/dbt-package"}'` |
| dbt tarball | `'{"tarball":"https://example.org/package-1.0.0.tar.gz","name":"package_name"}'` |

`owner/package@version` is shorthand for a **dbt Hub** entry, following dbt's
package source semantics. It does not guess whether a GitHub repository exists.
Use a Git dependency entry for repositories outside dbt Hub. Hub versions and Git
revisions are required. Native Hub version constraints are passed through to dbt
and frozen by its resolved lock file; exact versions/commit SHAs are preferable
for reproducible inputs. Relative local paths are resolved from the caller's
working directory. Git dependencies require Git on `PATH`.

The invocation targets the selected package's actual `dbt_project.yml` namespace,
which may differ from its repository or Hub name. The macro name must be an
unqualified identifier. Standard dbt dependency documentation is available at
[dbt packages](https://docs.getdbt.com/docs/build/packages).

The selected package and all transitive dependencies must support dbt v2.
Check their `require-dbt-version` declarations, v2 compatibility badges on
[dbt Hub](https://hub.getdbt.com/), and the macro's implementation. A package
that worked with dbt Core 1.x may need an updated release, even when its selected
macro only generates SQL. See dbt's [v2 package compatibility
guidance](https://docs.getdbt.com/docs/build/packages#dbt-v2-package-compatibility).
The examples use the [v2-compatible dbt-utils
1.4.1 release](https://hub.getdbt.com/dbt-labs/dbt_utils/).

## Relations and CTE inputs

Arguments accept JSON-compatible strings, booleans, numbers, arrays, objects,
and nulls. Integers must be between `-2**63` and `2**64 - 1`; values outside this
range are rejected to avoid silent precision loss in the native engine.
Floating-point values must be finite. Two singleton object forms receive special
treatment, including when nested inside ordinary lists or dictionaries.

### Native Relation

```json
{"relation":{"$relation":"my-project.raw.events"}}
```

This becomes an actual adapter-specific dbt Relation, constructed without a
warehouse request. BigQuery accepts three-part `project.dataset.table` paths or
a single pair of backticks around the whole path, such as
`` `my-project.raw.events` ``. Database names may contain hyphens; table partition
and snapshot decorators are accepted. Individually quoted parts, whitespace,
embedded dots, and other ambiguous formats are rejected with a format hint.

For a macro that returns a complete query such as
`SELECT COUNT(*) AS n FROM {{ relation }}`, no template is required.

### SQL-backed CTE

```json
{"relation":{"$cte":"SELECT * FROM raw.events WHERE active"}}
```

This supplies a generated **identifier string**, not a native Relation. The tool
places the input query in a CTE and passes its name to the macro. It is suitable
for macros that interpolate a relation-like identifier into SQL; it cannot support
catalog introspection on a physical relation.

With no template, CTE inputs produce this statement shape:

```sql
WITH __dbt_run_macro_HASH_input_0 AS (
    SELECT * FROM raw.events WHERE active
),
__dbt_run_macro_HASH_result AS (
    -- selected macro's complete query
)
SELECT * FROM __dbt_run_macro_HASH_result
```

CTE descriptors contain SQL text; embedded Jinja is not evaluated. Multiple CTE
inputs receive distinct, deterministic names. The automatic wrapper
assumes the macro returns a query suitable for a CTE body. SQL fragments need a
custom template. Input SQL and Jinja templates are trusted code-generation input;
this tool is not a SQL sandbox.

Descriptors must contain exactly one reserved key with a nonempty string value.
Mixing a reserved key with extra fields is an error. Other dictionaries retain
their ordinary JSON meaning. Ordinary string arguments are serialized as data
and are never reinterpreted as Jinja source.

## Templates

Use `{{ macro() }}` to invoke the selected macro with its typed named arguments.
For example, a ratio macro returning an expression can use:

```sql
SELECT {{ macro() }} AS ratio
FROM raw.orders
```

`{{ input_ctes() }}` emits comma-separated input CTE definitions, without `WITH`:

```sql
WITH
{{ input_ctes() }},
result AS (
    {{ macro() }}
)
SELECT * FROM result
```

Templates with CTE arguments must include `input_ctes()`. Without CTE arguments,
it emits an empty string. The template controls valid SQL placement and commas.
Templates must contain at least one active `macro()` placeholder. Both placeholders
take zero arguments and appear in Jinja output expressions; filters are supported.
Ordinary dbt Jinja, local variables, loops, comments, raw blocks, and whitespace
control remain available. Placeholder text inside strings, comments, and raw
blocks is left alone. Rendering does not infer whether the macro returns an
expression, predicate, column list, or complete query.

## Offline behavior and limitations

Each invocation creates an isolated disposable project, installs/restores its
dependencies, generates `models/__invoke.sql`, and invokes the full `dbt` v2
engine in a separate worker process. It never runs or materializes the generated
model. This is v2 compilation, with v2's macro and package compatibility rules.

Supported pure SQL-generating macros need no warehouse credentials. The
generated BigQuery profile uses dummy values. Compilation disables warehouse
introspection and SQL static analysis; it renders Jinja without validating the
result against BigQuery.

**Dependency downloads can require network access.** A warm dependency cache or
a fully local dependency tree supplies package inputs for offline rendering.
Linux validation with dbt 2.0.20 rendered a native Relation using a fresh
`XDG_CACHE_HOME` while native IPv4/IPv6 socket creation was blocked; this render
path did not require a separate driver download. Upstream dbt modes that
initialize warehouse connections may download drivers on first use.
`--dry-run` still resolves dependencies; it prints generated files to stderr
without compiling or verifying that the selected macro exists.

Macros using `run_query`, catalog introspection, warehouse-dependent adapter
methods, or operational side effects are unsupported. dbt's underlying failure is
reported; an adapter error alone is not proof that the macro queried a warehouse.
Packages requiring additional project configuration or undeclared resources can
also fail with their dbt errors. Successful compilation does not validate SQL
against BigQuery.

A conservative compatibility check examines the generated wrapper and its
reachable macro dependencies before returning SQL. It rejects catalog method
references, such as `adapter.get_columns_in_relation`, and dynamic adapter method
lookup, including in conditional branches that would not execute. Calls to
methods with catalog names are rejected on any object, including helper
arguments. Package macro functions with the same names remain allowed when
their implementations only generate SQL. Unrelated macros elsewhere in the
package are not checked. This rejects known catalog access that dbt v2 may
otherwise render using placeholder metadata. Macro execution is not sandboxed.

BigQuery is the only supported adapter. Adapter profiles and identifier
parsers live behind an internal registry to allow future adapters without
changing `invoke()`. Other adapters require their own offline validation before
being enabled. No database credentials are read from your dbt profiles.

## Cache and troubleshooting

- Dependency snapshots live in the platform's user cache directory for `dbt-run-macro`.
  Set `DBT_RUN_MACRO_CACHE_DIR` to choose a different cache directory.
- Cache identity includes the dependency declaration, dbt v2 engine version,
  selected adapter, and resolved dependency lock state. Macro arguments and
  templates do not affect it.
- Process locks and atomic publication protect concurrent calls. Models, profiles,
  and compiled artifacts are always invocation-specific.
- Mutable local dependencies, including transitive local dependencies, bypass the
  persistent cache. Corrupt or incomplete cache records are rebuilt.
- `--no-cache` bypasses cache reads and writes and performs fresh resolution.
  Use it to refresh a branch, moved tag, or version constraint.
- `--keep-project` retains the generated workspace on success or failure and
  reports its path on stderr. Otherwise it is removed.

For macro errors, check its named arguments, whether it returns a complete query
or a fragment, and whether it requires a warehouse. The bundled
[dbt-run-macro skill](skills/dbt-run-macro/SKILL.md) provides assistant-facing guidance.

## Development and validation

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked python -m unittest discover -s tests -v
uv build --no-sources
uv run --locked python scripts/benchmark.py
```

Run the [real-package demo smoke tests](tests/smoke/test_examples.py) separately:

```sh
uv run --locked python -m unittest discover -s tests/smoke -v
```

These four checks execute the example files from outside the checkout, compare
the Python and CLI SQL, and verify that diagnostics stay on stderr. They warm
the pinned `dbt-utils` dependency cache online, then render with native networking
blocked on Linux. CI runs them in a separate Ubuntu/Python 3.12 job. Default test
discovery in `tests` runs only the local fixture suite.

`uv.lock` is versioned. CI tests Python 3.11–3.13 on Linux and Python 3.12 on
Windows/macOS. Integration tests use the tiny v2-compatible local fixture package
and a temporary Git repository, with no warehouse credentials or remote package
downloads. On Linux, a test-only native guard blocks IPv4/IPv6 socket creation
by dbt and its subprocesses. Other platforms use Python socket interception;
native offline behavior has not been established there by this guard.

Local validation on 2026-12-20 passed on Linux with Python 3.11.13, 3.12.3, and
3.13.7 using dbt 2.0.20. The README's dbt-utils 1.4.1 examples were also exercised
through Python and the CLI, including SQL-only stdout from outside the checkout.
Wheel and source distributions were installed and exercised in clean
environments. Windows/macOS execution is configured in CI and has not been
verified locally.

`scripts/benchmark.py` measures fresh dependency resolution and warm invocations
separately, including subprocess startup, using a local Git fixture. It sets no
performance threshold. Use `--package` to measure another standard package
reference. The cache reuses dependencies, not an initialized engine or parsed
project. Results vary with machine load and dependency versions; the local Git
fixture excludes remote package download latency.

A local benchmark on 2026-12-20 with Linux x86_64, Python 3.12.3, dbt 2.0.20,
and the temporary Git fixture measured:

| Invocation | Seconds |
| --- | ---: |
| Cold dependency resolution and compile | 0.75 |
| First warm invocation | 1.10 |
| Second warm invocation | 0.82 |
| Third warm invocation | 0.65 |
| Warm median | 0.82 |

Each call starts a fresh worker. A warm dependency cache does not guarantee that
an individual invocation is faster; these observations are not a performance
threshold.

The source distribution includes the examples, fixture, tests, scripts, and
Agent Skills documentation. The wheel contains the Python library and command.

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
