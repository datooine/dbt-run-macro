# CLI and Python

Install `dbt-run-macro` in the Python environment that will run the
`dbt-run-macro` command. The Python import remains `dbt_run_macro`.
Installation includes the full `dbt` v2 distribution (`>=2.0.20,<2.1`), which
provides BigQuery support without a separate `dbt-bigquery` Python package.
The former `dbt-run-macro[bigquery]` install remains a compatibility alias. The
tool does not support dbt Core 1.x or `dbt-oss`.

For migration from another dbt engine, create a clean virtual environment and
install `dbt-run-macro` there. `dbt-core` and `dbt-oss` share Python namespace
files with `dbt`; mixed engine installations are rejected.

```text
dbt-run-macro <macro> <package> bigquery [--args JSON] [--template PATH]
           [--dry-run] [--no-cache] [--keep-project]
```

`macro` is unqualified. `--args` is a JSON object of named arguments; omit it to
use defaults. Integers must be between `-2**63` and `2**64 - 1`; floating-point
values must be finite. Successful stdout is only SQL with a trailing newline.
Logs and errors go to stderr; failures leave stdout empty. Redirect stdout to save SQL.
Exit codes: `0` success, `1` dependency/compilation failure, `2` invalid input or
configuration. No execution, `run-operation`, positional-argument, or output-file
options exist.

The package argument uses dbt dependency declarations. Hub shorthand
`dbt-labs/dbt_utils@1.4.1` means a Hub package, never an inferred GitHub repository.
For Git or local sources, pass a JSON-encoded standard dbt dependency entry:

```sh
dbt-run-macro my_macro \
  '{"git":"https://github.com/owner/repo.git","revision":"v1.0.0"}' \
  bigquery --args '{"value":"example"}'
```

Local entries use `{"local":"/path/to/package"}`. Git subdirectories use dbt's
`subdirectory` field. Namespace selection comes from installed `dbt_project.yml`.
Prefer an exact Hub version or Git commit SHA. dbt resolves transitive dependencies
and produces the dependency lock file.

Use v2-compatible releases of the selected package and every transitive
dependency. Check their `require-dbt-version` and dbt Hub compatibility badges;
dbt Core 1.x support alone is insufficient. The examples use
[dbt-utils 1.4.1](https://hub.getdbt.com/dbt-labs/dbt_utils/), which declares v2
compatibility.

```python
from dbt_run_macro import invoke

sql = invoke(
    "generate_surrogate_key", "dbt-labs/dbt_utils@1.4.1", "bigquery",
    args={"field_list": ["id"]},
    template="SELECT {{ macro() }} AS key FROM raw.orders",
)
```

Python `template` is source text; CLI `--template` is a file path. `invoke()`
returns `str`; invalid inputs raise `ValueError`, dependency/compile errors raise
`RuntimeError`. Diagnostics go to stderr.

`--dry-run` shows generated files without compilation, but may download
dependencies. `--keep-project` preserves and reports the project even after an
error. `--no-cache` resolves fresh dependencies without reading or writing the
cache. Local dependencies bypass the persistent cache. Inspect the macro and
retained model when compilation fails; do not configure warehouse credentials
to work around an unsupported warehouse-dependent macro.

Catalog method references and dynamic adapter method lookup in the generated
wrapper or its reachable macro dependencies cause a compatibility error. This
check includes conditional branches that would not execute. Choose a macro that
generates SQL from its supplied arguments. Methods with catalog names are
rejected on any object, including helper arguments. Package macro functions
with the same names remain allowed when they only generate SQL; unrelated
macros in the same package do not block compilation.

Use cached or fully local package dependencies for offline rendering. The
supported render path was validated with dbt 2.0.20 on Linux using a fresh
`XDG_CACHE_HOME` and blocked native network access, without a driver download.
Supported SQL-generating macros compile with dummy profile values and no
warehouse credentials; macros and templates remain trusted code-generation
inputs.
