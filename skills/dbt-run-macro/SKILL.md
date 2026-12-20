---
name: dbt-run-macro
description: Render SQL-generating dbt package macros into SQL using the dbt-run-macro Python distribution and dbt-run-macro CLI, including native Relations, CTE inputs, and templates for fragments. Use for macro compilation outside a maintained dbt project; warehouse execution and operational macros are unsupported.
---

Use `dbt-run-macro` to return compiled SQL from a known dbt package macro. It exposes
one Python function and one CLI, installed from the `dbt-run-macro` PyPI
distribution. The Python import is `dbt_run_macro`. BigQuery is the supported
adapter. The tool uses the full `dbt` v2 engine (`>=2.0.20,<2.1`); dbt Core 1.x
and `dbt-oss` are unsupported. Migrate from another dbt engine by installing into
a clean virtual environment; mixed engine installations share namespace files
and are rejected.

Inspect the macro's source or package documentation to identify its named
arguments, defaults, SQL shape, and adapter requirements. Choose a reproducible
package reference using dbt's source semantics. Confirm that the selected
package and its transitive dependencies support dbt v2; a dbt Core 1.x-compatible
package may require a newer release. Check `require-dbt-version` and dbt Hub's
v2 compatibility information. Macro discovery and signature inference are not
features of the tool; do not invent package names or arguments.

- Read [CLI and Python usage](references/cli.md) for installation, dependency
  declarations, output handling, and troubleshooting controls.
- Read [Relations and CTEs](references/relations-and-ctes.md) when supplying a table
  or a SQL query as input. A CTE name is a string, not a native dbt Relation.
- Read [Templates](references/templates.md) when the macro returns an expression,
  predicate, column list, or another fragment rather than a complete query.

Prefer a macro that generates SQL without requesting warehouse metadata. Macros
using `run_query`, catalog introspection, or operational side effects cannot be
rendered by this tool. Report the underlying dbt error and inspect the macro
before attributing an ambiguous adapter failure to warehouse access.

The generated wrapper and its reachable macro dependencies receive a
conservative compatibility check. Catalog method references and dynamic adapter
method lookup are rejected even in conditional branches that would not execute.
Calls to methods with catalog names are rejected on any object, including
helper arguments. Package macro functions with the same names remain allowed
when they only generate SQL. Unrelated macros elsewhere in the package do not
prevent rendering.

Preserve the requested outcome: return or save the generated SQL as requested.
Compilation does not validate SQL against the warehouse and does not authorize
executing it. Dependency installation may need network access; use cached or
fully local dependencies for offline rendering. The supported render path was
validated on Linux with native network access blocked and a fresh
`XDG_CACHE_HOME`, without a driver download. Compilation of supported macros
needs no warehouse credentials. Templates and input SQL are trusted
code-generation inputs, not a SQL sandbox.
