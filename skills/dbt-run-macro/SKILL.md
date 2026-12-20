---
name: dbt-run-macro
description: Render complete SQL/Jinja templates using callable dbt package macros through the dbt-run-macro Python render API or file-based CLI, including repeated calls, multiple packages, JSON context, native Relations, and explicit CTE composition. Warehouse execution and catalog-dependent macros are unsupported.
---

Use `dbt-run-macro` to compile a complete SQL template with declared package
macros. Import `render` from `dbt_run_macro`, or use the `dbt-run-macro` CLI.
BigQuery and the full `dbt` v2 engine (`>=2.0.20,<2.1`) are supported. Install
into a clean environment when migrating from another dbt engine; mixed
`dbt-core`/`dbt-oss` installations share namespace files and are rejected.

Inspect macro source or documentation for its name, signature, SQL shape, and
adapter requirements. A binding contains `name`, `package`, and an optional
`alias` defaulting to `name`. Call the alias with arguments directly in Jinja;
several bindings and repeated calls can share one template. Repeated package
sources are resolved together once. Do not invent macro names or signatures.

- Read [CLI and Python](references/cli.md) for the API, JSON files, package
  declarations, output contracts, and troubleshooting controls.
- Read [Templates](references/templates.md) for callable aliases, `data` context,
  native Jinja composition, and complete SQL layout.
- Read [Relations and CTEs](references/relations-and-ctes.md) for static context
  descriptors. A `$cte` value becomes an identifier string, not a Relation.

Python `render(template, macros, adapter, context=...)` accepts template source
text. The CLI accepts a template file path, `--adapter`, `--macros` pointing
to a JSON binding array, and optional `--context` pointing to a JSON object.
Context is available only under `data`; it does not replace dbt globals.

Every render uses a full template. Put expressions in a `SELECT`, place complete
queries where they belong, and write `WITH`, commas, and result composition
explicitly. When context contains `$cte` descriptors, call `input_ctes()` to
place their definitions. The tool does not add a query wrapper. An empty binding
list can render plain SQL/Jinja.

Use v2-compatible package revisions and transitive dependencies. Hub shorthand
means Hub, not GitHub; non-Hub repositories use a native Git source object with
`git`, `revision`, and optional `subdirectory`. Namespace selection follows the
installed project's metadata. Private SSH repositories need external Git/SSH
authentication; warehouse credentials are not required for supported macros.

Prefer macros that generate SQL from supplied arguments. `run_query`, catalog
introspection, warehouse-dependent methods, and operational side effects are
unsupported. A conservative check of the template and reachable macro bodies
rejects known catalog methods and dynamic adapter lookup, including inactive
branches and object method calls through helpers. Unrelated macros elsewhere
in a package do not prevent rendering. Inspect the underlying dbt diagnostic
before attributing an ambiguous failure to warehouse access.

Return or save generated SQL as requested. Successful stdout contains only SQL;
diagnostics go to stderr and failures emit no partial SQL. Dependency downloads
may require network access; cached or local inputs permit offline dependency
resolution. Templates and package code are trusted inputs, not an execution
sandbox. Compilation does not authorize or perform warehouse execution.
