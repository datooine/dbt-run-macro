# CLI and Python

Install `dbt-run-macro`; the Python import is `dbt_run_macro`. The full `dbt`
v2 distribution (`>=2.0.20,<2.1`) includes BigQuery support. The old
`dbt-run-macro[bigquery]` installation remains an empty compatibility extra.
Use a clean virtual environment rather than mixing `dbt`, `dbt-core`, or
`dbt-oss` distributions.

```text
dbt-run-macro model.sql --adapter bigquery --macros macros.json
              [--context context.json] [--dry-run] [--no-cache] [--keep-project]
```

The template is a file path. `macros.json` is an array of bindings, for
example:

```json
[
  {
    "name": "generate_surrogate_key",
    "alias": "surrogate_key",
    "package": "dbt-labs/dbt_utils@1.4.1"
  },
  {"name": "safe_divide", "package": "dbt-labs/dbt_utils@1.4.1"}
]
```

`alias` defaults to `name`. Macro names are unqualified; aliases must be unique
identifiers and avoid reserved dbt/tool names, naming hooks, and dispatch
prefixes such as `default__` or `bigquery__`. Repeated sources are deduplicated
and resolved together. JSON is read from files, not inline CLI arguments.
`--context` requires a JSON object; omitting it supplies `{}`. Relative input
file and local dependency paths resolve from the caller's working directory.

```python
from dbt_run_macro import render

sql = render(
    "SELECT {{ surrogate_key(['id']) }} AS key FROM raw.orders",
    [{
        "name": "generate_surrogate_key",
        "alias": "surrogate_key",
        "package": "dbt-labs/dbt_utils@1.4.1",
    }],
    "bigquery",
)
```

Python receives template source text and returns `str`. Its `context` keyword
accepts a JSON-compatible dictionary or `None`; values are available through
`data`. Integers must be between `-2**63` and `2**64 - 1`; floats must be finite.
An empty macro list is valid for plain templates. Invalid input raises
`ValueError`; dependency or compile failures raise `RuntimeError`.

Successful stdout is only SQL with a trailing newline; logs, errors, macro
`log()`/`print()` output, and retained paths go to stderr. Failures leave stdout
empty. Exit codes: `0` success, `1` dependency/compile failure, `2` invalid input
or configuration. Help and version print to stdout. Redirect SQL with the shell;
there is no warehouse execution command.

## Package sources

A binding's `package` is a Hub shorthand string or native dependency object:

```json
{"name":"my_macro","package":{"git":"https://github.com/owner/repo.git","revision":"v1.0.0","subdirectory":"dbt"}}
```

Hub shorthand `dbt-labs/dbt_utils@1.4.1` never infers a GitHub repository.
Git requires an explicit revision; a full commit SHA is best for reproducibility.
Local entries use `{"local":"/path/to/package"}`. The actual namespace comes
from installed `dbt_project.yml`, not the repository name. Private SSH URLs need
working external SSH authentication. All selected and transitive packages must
support dbt v2; a Git revision does not receive Hub-specific compatibility patches.

`--dry-run` resolves dependencies and prints generated files without compiling;
it may download packages and does not verify macro existence. `--keep-project`
retains the workspace even on errors. `--no-cache` bypasses reads and writes and
resolves fresh dependencies. Local dependencies bypass persistent snapshots.

Inspect macro arguments, the complete template, and retained files when
compilation fails. Warehouse queries and catalog methods are unsupported; do
not configure warehouse credentials to work around that restriction. Package
macros with known catalog method calls or dynamic adapter lookup are rejected
conservatively, including inactive branches. Templates and packages remain
trusted code-generation inputs.
