---
name: dbt-run-macro
description: Compile SQL/Jinja templates using native package-qualified dbt macros through the dbt-run-macro Python render API or CLI, with ordinary SQL composition and native dbt variables. Warehouse execution and catalog-dependent macros are unsupported.
---

Use `dbt-run-macro` to compile a complete SQL/Jinja template with package
dependencies. Import `render` from `dbt_run_macro`, or use the `dbt-run-macro`
CLI. Supported adapters are `bigquery`, `snowflake`, and `duckdb`, bundled with
the full `dbt` v2 engine (`>=2.0.20,<2.1`). No adapter extras or separate adapter
Python packages are needed. Dummy offline profiles require no warehouse
credentials.
Use a clean environment when migrating from another dbt engine; mixed
`dbt-core`/`dbt-oss` installations share namespace files and are rejected.

Inspect package source or documentation for macro names, signatures, SQL shape,
and adapter requirements. Use native package-qualified calls such as
`dbt_utils.generate_surrogate_key(['customer_id', 'order_id'])`. One template
can call several macros or repeat calls with different arguments. List each
package source in `packages`; repeated sources are deduplicated and resolved
together with their transitive dependencies.

Choose `adapter` explicitly. It controls native dispatch, macro-generated types,
identifier quoting, Relations, and `target.type`; handwritten SQL is not
translated. Select packages and SQL that support that adapter. The shipped
dbt-event-patterns sessionization demo supports BigQuery only.

- Read [CLI and Python](references/cli.md) for the API, inline package arguments,
  native `--vars` mapping, output contracts, and troubleshooting controls.
- Read [Templates](references/templates.md) for native calls, SQL composition,
  variables, defaults, and package-internal variable behavior.
- Read [SQL CTEs and Relations](references/relations-and-ctes.md) when composing
  queries or calling a macro that expects a native Relation object.

Python `render(template, packages, adapter, vars=...)` accepts template source
text. The CLI takes a template file, `--adapter`, and optional inline `--packages`
arguments. Entries accept Hub shorthand, `git+URL@revision`, or a native JSON
dependency object quoted as one argument. Optional `--vars` is an inline YAML
mapping, including JSON, using dbt's native syntax. Supplied SQL is passed to
dbt unchanged; there is no Python/Jinja rendering pass.

Write ordinary SQL CTEs and subqueries explicitly. Pass a CTE name as a string
to macros accepting relation-like identifiers. Construct `api.Relation.create`
in Jinja only when a macro requires a native Relation. dbt compiles the SQL;
the tool does not add query composition automatically.

Variables are forwarded through native dbt `--vars` for both dependency
resolution and compilation. They reach template and package-internal `var()`
calls. Use native defaults with `var('name', default)`; a missing required
variable produces the underlying dbt error. Variables affect dependency cache
identity because package declarations can use them. Warm the same variable
representation before relying on an offline snapshot.

Use v2-compatible packages and transitive dependencies. Hub shorthand means
Hub; non-Hub repositories use `git+URL@revision` or a native Git object with
`git`, `revision`, and optional `subdirectory`. Use an explicit Git tag or full
commit SHA; shortened hashes are not expanded. Native calls use the installed
project's actual namespace. Private SSH repositories need external Git/SSH
authentication.

For example, `git+https://github.com/datooine/dbt-event-patterns.git@0.1.0`
supplies `dbt_event_patterns.sessionize_events(...)`. Pass an ordinary CTE name
as its `relation` and keep optional warehouse-backed collision validation off.
The [runnable examples](../../examples/README.md) include SDK and shell forms.

Prefer macros that generate SQL from supplied arguments. `run_query`, catalog
introspection, warehouse-dependent methods, and operational side effects are
unsupported. A conservative check of the template and reachable macro bodies
rejects known catalog methods and dynamic adapter lookup, including object
method calls through helpers. A catalog branch proven inactive from literal
arguments or simple static predicates can pass. Conditions requiring native
`var()` evaluation remain unknown and are checked conservatively. Unrelated
macros elsewhere in a package do not prevent rendering. Inspect dbt's diagnostic before
attributing an ambiguous failure to warehouse access.

Return or save generated SQL as requested. Successful stdout contains SQL;
diagnostics go to stderr and failures emit no partial SQL. Package downloads
may require network access; supported compilation needs no warehouse credentials.
Templates and package code are trusted inputs, not an execution sandbox.
Compilation does not authorize or perform warehouse execution.
