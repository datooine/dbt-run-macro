# CLI and Python

Install `dbt-run-macro`; import `render` from `dbt_run_macro`. The full `dbt`
v2 distribution (`>=2.0.20,<2.1`) includes the supported `bigquery`, `snowflake`,
and `duckdb` adapters. No adapter extras, separate adapter Python packages, or
warehouse credentials are needed; the tool supplies dummy offline profiles.
Use a clean virtual environment rather than mixing `dbt`, `dbt-core`, or
`dbt-oss` distributions.

```text
dbt-run-macro model.sql --adapter {bigquery,snowflake,duckdb}
              [--packages PACKAGE [PACKAGE ...]]
              [--vars 'YAML mapping'] [--dry-run] [--no-cache] [--keep-project]
```

The template is a file path. Package references are inline arguments:

```sh
dbt-run-macro model.sql --adapter bigquery \
  --packages dbt-labs/dbt_utils@1.4.1 \
             git+https://github.com/datooine/dbt-event-patterns.git@0.1.0
```

`--packages` accepts one or more entries and can be repeated. Omit it for a
plain SQL/Jinja template. No package-list file is needed.

Call macros by their native namespace in SQL, such as
`dbt_utils.generate_surrogate_key(['id'])`. Package sources are deduplicated
and resolved together. Relative file and local dependency paths resolve from
the caller's working directory.

```python
from dbt_run_macro import render

sql = render(
    "SELECT {{ dbt_utils.generate_surrogate_key(['id']) }} AS key FROM raw.orders",
    ["dbt-labs/dbt_utils@1.4.1"],
    "bigquery",
)
```

Python receives template source text and returns `str`. Its `vars` keyword
accepts a dictionary or `None`. CLI `--vars` accepts an inline YAML mapping,
including JSON: `--vars '{"minimum_quantity": 0}'`. Omission supplies an empty
mapping. Variables go to native dbt dependency resolution and compilation;
there is no separate Python/Jinja render step.

Pass `"snowflake"` or `"duckdb"` as the SDK's third argument, or select
`--adapter snowflake` / `--adapter duckdb` in the CLI. This changes native
dispatch, types, identifier quoting, Relations, and `target.type`. Handwritten
SQL is not translated. Packages must support the selected adapter; the shipped
sessionization demo remains BigQuery-only.

An empty package list is valid for plain templates. SDK variables must use
JSON-compatible values; integers must be between `-2**63` and `2**64 - 1`, and
floats must be finite. Invalid input raises `ValueError`; dependency or compile
failures raise `RuntimeError`.

Successful stdout is SQL with a trailing newline; logs, errors, macro
`log()`/`print()` output, and retained paths go to stderr. Failures leave stdout
empty. Exit codes: `0` success, `1` dependency/compile failure, `2` invalid input
or configuration. Help and version print to stdout. Redirect SQL with the shell;
there is no warehouse execution command.

## Package sources

A package entry is Hub shorthand, `git+URL@revision`, or a native dependency
object. The SDK takes a list of strings/dictionaries; quote a native JSON
object as a single CLI argument:

```sh
dbt-run-macro model.sql --adapter bigquery \
  --packages '{"git":"https://github.com/owner/repo.git","revision":"v1.0.0","subdirectory":"dbt"}'
```

Hub shorthand never infers a GitHub repository. Git requires an explicit
revision; use a tag or full commit SHA. Local entries use
`{"local":"/path/to/package"}`. Native calls use the installed project's
`dbt_project.yml` namespace, which can differ from its repository name. Private
SSH URLs require external authentication. Selected and transitive packages must
support dbt v2; a Git revision does not receive Hub-specific compatibility patches.
Shortened commit hashes are not expanded.

`--dry-run` resolves dependencies and prints generated files without compiling;
it may download packages and does not verify macro existence. `--keep-project`
retains the workspace even on errors. `--no-cache` bypasses reads and writes.
Local dependencies bypass persistent snapshots.

Variables affect cache identity because dependencies can use native `var()`.
CLI variable text is preserved; equivalent YAML and JSON representations can
select different cache entries. Use the same representation when warming a
cache for offline calls.

Inspect macro arguments, native variables, SQL composition, and retained files
when compilation fails. Warehouse queries and catalog methods are unsupported;
do not configure warehouse credentials to work around that restriction.
Templates and packages remain trusted code-generation inputs.
