# Native SQL/Jinja templates

Supply the complete SQL/Jinja source to `render`, or its file path to the CLI.
List package sources and call their macros using native project namespaces:

```sql
SELECT
    {{ dbt_utils.generate_surrogate_key(['customer_id', 'order_id']) }} AS order_key,
    {{ dbt_utils.generate_surrogate_key(['customer_id']) }} AS customer_key,
    {{ dbt_utils.safe_divide(numerator='revenue', denominator='quantity') }} AS unit_revenue
FROM raw.orders
WHERE quantity >= {{ var('minimum_quantity', 1) }}
```

Arguments follow normal dbt Jinja semantics. Calls can appear several times,
use positional or named arguments, and participate in native assignments,
loops, filters, and conditionals. Macro return values retain their Jinja types.
The supplied template becomes the model unchanged; there is no separate Python
or Jinja rendering pass.

Select `bigquery`, `snowflake`, or `duckdb` explicitly. The adapter determines
native macro dispatch, generated types, quoting, Relations, and `target.type`.
Handwritten SQL stays as supplied; it is not translated between SQL dialects.
The surrogate-key and combined examples use portable input SQL, while the
dbt-event-patterns sessionization macro supports BigQuery only.

## Native variables

Pass `vars={"minimum_quantity": 0}` through the SDK or
`--vars '{"minimum_quantity": 0}'` through the CLI. The CLI accepts an inline
YAML mapping, including JSON. Values are forwarded through native dbt `--vars`
during dependency resolution and compilation, so package-internal `var()` calls
receive them too. For example, dbt-utils reads
`surrogate_key_treat_nulls_as_empty_strings` inside `generate_surrogate_key`.

`var('name', default)` uses a default for an omitted value. A missing required
`var('name')` produces dbt's compilation error. Values do not become arbitrary
top-level Jinja globals or acquire automatic SQL quoting. Variables can also
configure package dependencies and therefore participate in cache identity.

## Ordinary SQL composition

If a macro returns an expression, place it in a `SELECT`. If it returns a query,
place that query inside normal SQL composition:

```sql
WITH updates AS (
    SELECT 1 AS customer_id, 10 AS updated_at
    UNION ALL SELECT 1, 20
),
result AS (
    {{ dbt_utils.deduplicate('updates', 'customer_id', 'updated_at DESC') }}
)
SELECT * FROM result
```

The string `'updates'` names a CTE. The template supplies its rows, `WITH`,
commas, result CTE, and final `SELECT`. An empty package list permits plain
SQL/Jinja templates.
