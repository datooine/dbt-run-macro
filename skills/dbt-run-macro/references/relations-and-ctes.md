# Relations and SQL-backed CTEs

Place descriptors in the static `context` object, which is exposed under `data`.
They work recursively in arrays and ordinary objects.

## Native Relation

```json
{"table":{"$relation":"my-project.raw.events"}}
```

`data.table` becomes a native BigQuery Relation constructed without a warehouse
request. Pass it to a SQL-generating macro expecting a Relation. Identifiers
have exactly three parts, optionally enclosed together in one pair of backticks.
Individually quoted parts, embedded dots, and whitespace are rejected. The dbt
adapter supplies quoting; project names may contain hyphens and table decorators
are accepted.

## Query-backed CTE

```json
{"updates":{"$cte":"SELECT 1 AS customer_id, 10 AS updated_at"}}
```

`data.updates` becomes a generated identifier string, not a native Relation.
It works with macros that interpolate relation-like identifiers into SQL; it
cannot provide catalog metadata. The template must explicitly emit the input
CTE definitions with `input_ctes()`:

```sql
WITH {{ input_ctes() }}
{{ deduplicate(data.updates, 'customer_id', 'updated_at DESC') }}
```

The tool does not add a result wrapper. Multiple inputs receive distinct,
deterministic identifiers. The template owns `WITH`, commas, and surrounding
query composition; see [templates](templates.md).

Descriptors require exactly one reserved key and a nonempty string value.
Defining a `$cte` dictionary dynamically inside Jinja does not register a CTE.
CTE SQL and ordinary strings are data, so embedded Jinja is not re-evaluated.
An ordinary SQL string does not automatically create a CTE.

Other JSON values retain their types. Integers must be between `-2**63` and
`2**64 - 1`, including in nested values; floats must be finite. Context keys may
be arbitrary strings, accessible through `data['some-key']` when dot notation
is unsuitable.
